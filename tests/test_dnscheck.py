"""解析校验的解析与判定。

这里不联外网：报文用手工拼的固定字节喂进去，判定用假的查询函数替换掉，
这样「解析器答了什么」和「我们怎么下结论」两件事都能离线复现。
"""

import socket
import struct
import threading
import unittest
from unittest import mock

import requests

from dnsmanager import dnscheck
from dnsmanager.models import DNSRecord

A, NS, CNAME, MX, TXT, AAAA, SRV, CAA = 1, 2, 5, 15, 16, 28, 33, 257


def packet(qname: str, qtype: int, answers: list[tuple[int, int, bytes]],
           rcode: int = 0, ident: int = 0x1234) -> bytes:
    """拼一个回答报文：问题段 + N 条答案，答案的属主名用压缩指针指向问题。"""
    header = struct.pack("!HHHHHH", ident, 0x8180 | rcode, 1, len(answers), 0, 0)
    body = dnscheck.encode_name(qname) + struct.pack("!HH", qtype, 1)
    for rtype, ttl, rdata in answers:
        body += b"\xc0\x0c"
        body += struct.pack("!HHIH", rtype, 1, ttl, len(rdata)) + rdata
    return header + body


def text_rdata(text: str) -> bytes:
    """TXT 的字符段：每段一个长度字节。"""
    raw = text.encode("utf-8")
    return bytes([len(raw)]) + raw


def reply_to(request: bytes, rtype: int, rdata: bytes, ttl: int = 60) -> bytes:
    """按请求的 ID 和问题段拼一份回答，用来伪造 DoH 的响应体。"""
    ident = struct.unpack("!H", request[:2])[0]
    header = struct.pack("!HHHHHH", ident, 0x8180, 1, 1, 0, 0)
    answer = b"\xc0\x0c" + struct.pack("!HHIH", rtype, 1, ttl, len(rdata)) + rdata
    return header + request[12:] + answer


def fake_response(content: bytes = b"", status_code: int = 200) -> requests.Response:
    """真正的 requests.Response，只填脚本用到的两个字段。"""
    response = requests.Response()
    response.status_code = status_code
    response._content = content
    return response


def record(rtype: str = "A", value: str = "1.2.3.4", **kwargs) -> DNSRecord:
    return DNSRecord("r1", "example.com", "www", rtype, value, **kwargs)


class EncodeNameTest(unittest.TestCase):
    def test_labels_get_length_prefixes(self):
        self.assertEqual(dnscheck.encode_name("a.bc"), b"\x01a\x02bc\x00")

    def test_trailing_dot_is_ignored(self):
        self.assertEqual(dnscheck.encode_name("a.bc."), dnscheck.encode_name("a.bc"))

    def test_chinese_domain_becomes_punycode(self):
        raw = dnscheck.encode_name("中文.example.com")
        self.assertEqual(raw, b"\x0bxn--fiq228c\x07example\x03com\x00")

    def test_empty_name_is_rejected(self):
        with self.assertRaises(dnscheck.QueryFailed):
            dnscheck.encode_name("")


class BuildQueryTest(unittest.TestCase):
    def test_query_has_one_question_and_recursion_desired(self):
        data = dnscheck.build_query("www.example.com", "A", 0x1234)
        ident, flags, qd, an = struct.unpack("!HHHH", data[:8])
        self.assertEqual((ident, flags, qd, an), (0x1234, 0x0100, 1, 0))
        self.assertEqual(data[-4:], struct.pack("!HH", A, 1))

    def test_type_names_are_case_insensitive(self):
        self.assertEqual(dnscheck.build_query("a.com", "aaaa", 0),
                         dnscheck.build_query("a.com", "AAAA", 0))

    def test_unknown_type_is_rejected(self):
        with self.assertRaises(dnscheck.QueryFailed):
            dnscheck.build_query("a.com", "HINFO", 0)


class ParseResponseTest(unittest.TestCase):
    def test_a_record(self):
        data = packet("www.example.com", A, [(A, 300, socket.inet_aton("1.2.3.4"))])
        answer = dnscheck.parse_response(data, A)
        self.assertEqual(answer.values, ["1.2.3.4"])
        self.assertEqual(answer.ttl, 300)
        self.assertEqual(answer.rcode, 0)

    def test_several_answers_keep_the_shortest_ttl(self):
        data = packet("www.example.com", A, [
            (A, 600, socket.inet_aton("1.2.3.4")),
            (A, 120, socket.inet_aton("5.6.7.8")),
        ])
        answer = dnscheck.parse_response(data, A)
        self.assertEqual(sorted(answer.values), ["1.2.3.4", "5.6.7.8"])
        self.assertEqual(answer.ttl, 120)

    def test_zero_ttl_is_not_treated_as_unset(self):
        for first, second in ((0, 60), (60, 0)):
            with self.subTest(ttls=(first, second)):
                data = packet("www.example.com", A, [
                    (A, first, socket.inet_aton("1.2.3.4")),
                    (A, second, socket.inet_aton("5.6.7.8")),
                ])
                self.assertEqual(dnscheck.parse_response(data, A).ttl, 0)

    def test_null_mx_keeps_the_root_target(self):
        rdata = struct.pack("!H", 0) + b"\x00"
        data = packet("example.com", MX, [(MX, 60, rdata)])
        self.assertEqual(dnscheck.parse_response(data, MX).values, ["0 ."])

    def test_cname_target_keeps_no_trailing_dot(self):
        data = packet("cdn.example.com", CNAME,
                      [(CNAME, 60, dnscheck.encode_name("target.example.net"))])
        self.assertEqual(dnscheck.parse_response(data, CNAME).values,
                         ["target.example.net"])

    def test_cname_answers_are_skipped_when_looking_for_a(self):
        data = packet("www.example.com", A, [
            (CNAME, 60, dnscheck.encode_name("target.example.net")),
            (A, 60, socket.inet_aton("5.6.7.8")),
        ])
        self.assertEqual(dnscheck.parse_response(data, A).values, ["5.6.7.8"])

    def test_mx_keeps_the_preference(self):
        rdata = struct.pack("!H", 10) + dnscheck.encode_name("mail.example.net")
        data = packet("example.com", MX, [(MX, 600, rdata)])
        self.assertEqual(dnscheck.parse_response(data, MX).values, ["10 mail.example.net"])

    def test_srv_keeps_priority_weight_port(self):
        rdata = struct.pack("!HHH", 10, 5, 443) + dnscheck.encode_name("svc.example.net")
        data = packet("_https._tcp.example.com", SRV, [(SRV, 60, rdata)])
        self.assertEqual(dnscheck.parse_response(data, SRV).values,
                         ["10 5 443 svc.example.net"])

    def test_aaaa_is_written_compressed(self):
        rdata = socket.inet_pton(socket.AF_INET6, "2001:db8::1")
        data = packet("www.example.com", AAAA, [(AAAA, 60, rdata)])
        self.assertEqual(dnscheck.parse_response(data, AAAA).values, ["2001:db8::1"])

    def test_txt_chunks_are_joined(self):
        rdata = text_rdata("v=spf1 ") + text_rdata("-all")
        data = packet("example.com", TXT, [(TXT, 60, rdata)])
        self.assertEqual(dnscheck.parse_response(data, TXT).values, ["v=spf1 -all"])

    def test_txt_multibyte_character_split_across_chunks(self):
        raw = "中".encode()
        rdata = bytes([1]) + raw[:1] + bytes([2]) + raw[1:]
        data = packet("example.com", TXT, [(TXT, 60, rdata)])
        self.assertEqual(dnscheck.parse_response(data, TXT).values, ["中"])

    def test_txt_chunk_length_beyond_rdata_is_rejected(self):
        data = packet("example.com", TXT, [(TXT, 60, b"\x05ab")])
        with self.assertRaises(dnscheck.QueryFailed):
            dnscheck.parse_response(data, TXT)

    def test_caa_keeps_flags_and_tag(self):
        rdata = bytes([0, 5]) + b"issue" + b"letsencrypt.org"
        data = packet("example.com", CAA, [(CAA, 60, rdata)])
        self.assertEqual(dnscheck.parse_response(data, CAA).values,
                         ["0 issue letsencrypt.org"])

    def test_nxdomain_has_no_values_and_rcode_3(self):
        data = packet("www.example.com", A, [], rcode=3)
        answer = dnscheck.parse_response(data, A)
        self.assertEqual((answer.rcode, answer.values), (3, []))

    def test_truncated_flag_is_reported(self):
        data = bytearray(packet("www.example.com", A, [(A, 60, socket.inet_aton("1.2.3.4"))]))
        data[2] |= 0x02
        self.assertTrue(dnscheck.parse_response(bytes(data), A).truncated)

    def test_short_packet_is_rejected(self):
        with self.assertRaises(dnscheck.QueryFailed):
            dnscheck.parse_response(b"\x00" * 4, A)

    def test_broken_pointer_is_rejected(self):
        data = bytearray(packet("www.example.com", A, [(A, 60, socket.inet_aton("1.2.3.4"))]))
        data[12:14] = b"\xc0\xff"        # 指向报文外
        with self.assertRaises(dnscheck.QueryFailed):
            dnscheck.parse_response(bytes(data), A)


class ResponseCheckTest(unittest.TestCase):
    def test_id_mismatch_is_rejected(self):
        request = dnscheck.build_query("www.example.com", "A", 0x1111)
        reply = packet("www.example.com", A, [(A, 60, socket.inet_aton("1.2.3.4"))],
                       ident=0x2222)
        with self.assertRaises(dnscheck.QueryFailed):
            dnscheck._check(request, reply)

    def test_matching_id_passes(self):
        request = dnscheck.build_query("www.example.com", "A", 0x1111)
        reply = packet("www.example.com", A, [(A, 60, socket.inet_aton("1.2.3.4"))],
                       ident=0x1111)
        self.assertEqual(dnscheck._check(request, reply).values, ["1.2.3.4"])

    def test_mismatched_question_is_rejected(self):
        request = dnscheck.build_query("www.example.com", "A", 0x1111)
        reply = packet("other.example.com", A,
                       [(A, 60, socket.inet_aton("1.2.3.4"))], ident=0x1111)
        with self.assertRaises(dnscheck.QueryFailed):
            dnscheck._check(request, reply)

    def test_response_must_have_qr_set(self):
        request = dnscheck.build_query("www.example.com", "A", 0x1111)
        reply = bytearray(packet("www.example.com", A,
                                 [(A, 60, socket.inet_aton("1.2.3.4"))], ident=0x1111))
        struct.pack_into("!H", reply, 2, 0x0100)
        with self.assertRaises(dnscheck.QueryFailed):
            dnscheck._check(request, bytes(reply))

    def test_answer_for_unrelated_owner_is_ignored(self):
        request = dnscheck.build_query("www.example.com", "A", 0x1111)
        question = dnscheck.encode_name("www.example.com") + struct.pack("!HH", A, 1)
        answer = (dnscheck.encode_name("evil.example.net")
                  + struct.pack("!HHIH", A, 1, 60, 4) + socket.inet_aton("6.6.6.6"))
        reply = struct.pack("!HHHHHH", 0x1111, 0x8180, 1, 1, 0, 0) + question + answer
        self.assertEqual(dnscheck._check(request, reply).values, [])

    def test_answer_through_cname_chain_is_accepted(self):
        request = dnscheck.build_query("www.example.com", "A", 0x1111)
        question = dnscheck.encode_name("www.example.com") + struct.pack("!HH", A, 1)
        cname = (b"\xc0\x0c" + struct.pack("!HHIH", CNAME, 1, 120, len(
            dnscheck.encode_name("target.example.net")))
            + dnscheck.encode_name("target.example.net"))
        target = (dnscheck.encode_name("target.example.net")
                  + struct.pack("!HHIH", A, 1, 60, 4) + socket.inet_aton("1.2.3.4"))
        reply = (struct.pack("!HHHHHH", 0x1111, 0x8180, 1, 2, 0, 0)
                 + question + cname + target)
        answer = dnscheck._check(request, reply)
        self.assertEqual(answer.values, ["1.2.3.4"])
        self.assertEqual(answer.ttl, 60)


class MatchesTest(unittest.TestCase):
    def test_ip_formats_are_compared_as_addresses(self):
        self.assertTrue(dnscheck.matches(record("A", "1.2.3.4"), ["1.2.3.4"]))
        self.assertFalse(dnscheck.matches(record("A", "1.2.3.4"), ["1.2.3.5"]))
        self.assertTrue(dnscheck.matches(
            record("AAAA", "2001:db8::1"),
            ["2001:0db8:0000:0000:0000:0000:0000:0001"]))

    def test_cname_ignores_the_trailing_dot_and_case(self):
        self.assertTrue(dnscheck.matches(
            record("CNAME", "target.example.net"), ["Target.Example.NET."]))

    def test_mx_matches_host_and_priority(self):
        mx = record("MX", "mail.example.net", priority=10)
        self.assertTrue(dnscheck.matches(mx, ["10 mail.example.net."]))
        self.assertFalse(dnscheck.matches(mx, ["20 mail.example.net."]))
        self.assertFalse(dnscheck.matches(mx, ["10 other.example.net."]))

    def test_null_mx_matches_the_root_target(self):
        null_mx = record("MX", ".", priority=0)
        self.assertTrue(dnscheck.matches(null_mx, ["0 ."]))
        self.assertFalse(dnscheck.matches(null_mx, ["10 mail.example.net."]))
        # 腾讯云把优先级 0 读成 None，仍应按根目标匹配
        self.assertTrue(dnscheck.matches(record("MX", ".", priority=None), ["0 ."]))

    def test_srv_compares_all_four_fields(self):
        srv = record("SRV", "10 5 443 target.example.net")
        self.assertTrue(dnscheck.matches(srv, ["10 5 443 target.example.net."]))
        self.assertFalse(dnscheck.matches(srv, ["10 5 8443 target.example.net."]))

    def test_txt_is_case_sensitive(self):
        self.assertTrue(dnscheck.matches(record("TXT", "abc"), ["abc"]))
        self.assertFalse(dnscheck.matches(record("TXT", "abc"), ["ABC"]))

    def test_empty_answer_never_matches(self):
        self.assertFalse(dnscheck.matches(record("A", "1.2.3.4"), []))


def result(status: str, resolver_index: int = 0) -> dnscheck.CheckResult:
    return dnscheck.CheckResult(record(), dnscheck.RESOLVERS[resolver_index], status)


class ReportTest(unittest.TestCase):
    def test_all_resolvers_agreeing_is_ok(self):
        item = record()
        report = dnscheck.Report([item], [result("ok", 0), result("ok", 1)])
        self.assertEqual(report.verdict, "ok")

    def test_partial_propagation_is_not_ok(self):
        item = record()
        report = dnscheck.Report([item], [result("ok", 0), result("mismatch", 1)])
        self.assertEqual(report.verdict, "partial")

    def test_mismatch_beats_missing(self):
        item = record()
        report = dnscheck.Report([item], [result("mismatch", 0), result("missing", 1)])
        self.assertEqual(report.verdict, "mismatch")

    def test_paused_records_are_their_own_verdict(self):
        item = record()
        report = dnscheck.Report([item], [result("paused", 0), result("paused", 1)])
        self.assertEqual(report.verdict, "paused")

    def test_error_everywhere_is_error(self):
        item = record()
        report = dnscheck.Report([item], [result("error", 0), result("error", 1)])
        self.assertEqual(report.verdict, "error")

    def test_unreachable_resolver_does_not_spoil_a_good_answer(self):
        # 1.1.1.1 这类解析器在国内经常不通；那是本机的网络问题，不是记录的问题
        item = record()
        report = dnscheck.Report([item], [result("ok", 0), result("error", 4)])
        self.assertEqual(report.verdict, "ok")
        self.assertEqual(report.failed_queries, 1)

    def test_reference_resolvers_never_decide_the_verdict(self):
        # 运营商 DNS 会劫持不存在的域名，一省的地址也代表不了整个运营商
        item = record()
        isp = dnscheck.Resolver("202.96.128.86", "广东电信 DNS", reference=True)
        report = dnscheck.Report([item], [
            dnscheck.CheckResult(item, dnscheck.RESOLVERS[0], "ok"),
            dnscheck.CheckResult(item, isp, "mismatch"),
        ])
        self.assertEqual(report.verdict, "ok")
        # 参考组没回话也不算「结论覆盖不全」
        report = dnscheck.Report([item], [
            dnscheck.CheckResult(item, dnscheck.RESOLVERS[0], "ok"),
            dnscheck.CheckResult(item, isp, "error", message="超时"),
        ])
        self.assertEqual(report.failed_queries, 0)

    def test_ok_with_paused_record_stays_ok(self):
        active = record()
        paused = record(status="Disable")
        base = dnscheck.RESOLVERS[0]
        report = dnscheck.Report([active, paused], [
            dnscheck.CheckResult(active, base, "ok", ["1.2.3.4"], 60),
            dnscheck.CheckResult(paused, base, "paused", message="记录已暂停"),
        ])
        self.assertEqual(report.verdict, "ok")
        self.assertEqual(report.counts(), {"ok": 1, "paused": 1})

    def test_paused_with_error_record_is_error(self):
        failed = record()
        paused = record(status="Disable")
        base = dnscheck.RESOLVERS[0]
        report = dnscheck.Report([failed, paused], [
            dnscheck.CheckResult(failed, base, "error", message="超时"),
            dnscheck.CheckResult(paused, base, "paused", message="记录已暂停"),
        ])
        self.assertEqual(report.verdict, "error")

    def test_skipped_queries_are_not_reported_as_unanswered(self):
        item = record()
        report = dnscheck.Report([item], [
            dnscheck.CheckResult(item, dnscheck.RESOLVERS[0], "error",
                                 message="查询超时", attempted=False),
        ])
        self.assertEqual(report.failed_queries, 0)


def fake_query(name, rtype, resolver, timeout=dnscheck.DEFAULT_TIMEOUT):
    """假的 DNS 查询：223.5.5.5 答期望值，其它解析器答另一个值。"""
    if rtype == "NS":
        return dnscheck.Answer(values=["ns1.example.com", "ns2.example.com"], ttl=600)
    values = ["1.2.3.4"] if resolver.address == "223.5.5.5" else ["9.9.9.9"]
    return dnscheck.Answer(values=values, ttl=60)


class CheckRecordsTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(dnscheck, "query", side_effect=fake_query)
        self.query = patcher.start()
        self.addCleanup(patcher.stop)
        self.servers = (dnscheck.RESOLVERS[0], dnscheck.RESOLVERS[3])

    def test_each_record_gets_one_result_per_resolver(self):
        report = dnscheck.check_records([record()], resolvers=self.servers)
        self.assertEqual(len(report.results), 2)
        self.assertEqual(report.results[0].resolver, self.servers[0])
        self.assertEqual(report.results[0].status, "ok")
        self.assertEqual(report.results[1].status, "mismatch")

    def test_nameservers_are_looked_up_once(self):
        report = dnscheck.check_records([record()], resolvers=self.servers)
        self.assertEqual(report.nameservers, ["ns1.example.com", "ns2.example.com"])

    def test_paused_records_are_not_queried(self):
        paused = record(status="Disable")
        report = dnscheck.check_records([paused], resolvers=self.servers)
        self.assertEqual([item.status for item in report.results], ["paused", "paused"])
        self.assertEqual(self.query.call_count, 1)      # 只剩一次 NS 查询

    def test_progress_reaches_the_total(self):
        seen: list[tuple[int, int]] = []
        dnscheck.check_records([record()], resolvers=self.servers,
                               progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(seen[-1], (2, 2))

    def test_query_failures_become_error_rows(self):
        with mock.patch.object(dnscheck, "query",
                               side_effect=dnscheck.QueryFailed("超时")):
            report = dnscheck.check_records([record()], resolvers=self.servers)
        self.assertEqual({item.status for item in report.results}, {"error"})
        self.assertEqual(report.results[0].message, "超时")
        self.assertEqual(report.failed_queries, 2)

    def test_local_unsupported_type_is_not_an_unanswered_query(self):
        bad = record("HTTPS", "1 . alpn=h2")
        with mock.patch.object(dnscheck, "query",
                               side_effect=dnscheck.BadName("不支持校验 HTTPS 类型")):
            report = dnscheck.check_records([bad], resolvers=self.servers)
        self.assertEqual({item.status for item in report.results}, {"error"})
        self.assertTrue(all(not item.attempted for item in report.results))
        self.assertEqual(report.failed_queries, 0)

    def test_rcode_errors_are_not_counted_as_unanswered(self):
        with mock.patch.object(dnscheck, "query",
                               side_effect=lambda *a, **k: dnscheck.Answer(rcode=2)):
            report = dnscheck.check_records([record()], resolvers=self.servers)
        self.assertEqual({item.status for item in report.results}, {"error"})
        self.assertEqual(report.failed_queries, 0)

    def test_proxied_record_is_not_compared_with_its_origin_value(self):
        proxied = record(value="192.0.2.10", extra={"proxied": True})
        with mock.patch.object(dnscheck, "query", side_effect=fake_query):
            report = dnscheck.check_records([proxied], resolvers=self.servers)
        self.assertEqual({item.status for item in report.results}, {"proxied"})
        self.assertEqual(report.results[0].values, ["1.2.3.4"])
        self.assertEqual(report.verdict, "ok")
        self.assertEqual(report.counts(), {"ok": 1})

    def test_proxied_cname_without_matching_rr_answers_is_still_proxied(self):
        proxied = record("CNAME", "target.example.net", extra={"proxied": True})

        def empty_answer(name, rtype, resolver, timeout=dnscheck.DEFAULT_TIMEOUT):
            if rtype == "NS":
                return dnscheck.Answer(["ns1.example.com"])
            return dnscheck.Answer([], 60)

        with mock.patch.object(dnscheck, "query", side_effect=empty_answer):
            report = dnscheck.check_records([proxied], resolvers=self.servers)
        self.assertEqual({item.status for item in report.results}, {"proxied"})
        self.assertEqual(report.results[0].display, "已代理，不直接比对源站值")


class DohTest(unittest.TestCase):
    """UDP 不通时改走 HTTPS：这是唯一能借系统代理问国外解析器的路。"""

    RESOLVER = dnscheck.Resolver("223.5.5.5", "阿里云公共 DNS", "https://doh.example/dns-query")

    def patch_post(self, side_effect):
        patcher = mock.patch.object(requests, "post", side_effect=side_effect)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def patched_post_that_answers(self):
        def fake_post(url, data=None, headers=None, timeout=None):
            return fake_response(reply_to(data, A, socket.inet_aton("1.2.3.4")))
        return self.patch_post(fake_post)

    def test_doh_is_used_when_udp_fails(self):
        self.patched_post_that_answers()
        with mock.patch.object(dnscheck, "_exchange_udp",
                               side_effect=dnscheck.QueryFailed("查询超时（223.5.5.5）")):
            answer = dnscheck.query("www.example.com", "A", self.RESOLVER)
        self.assertEqual(answer.values, ["1.2.3.4"])
        self.assertEqual(answer.transport, "doh")

    def test_request_is_wireformat_on_the_doh_url(self):
        seen = {}

        def fake_post(url, data=None, headers=None, timeout=None):
            seen.update(url=url, headers=dict(headers or {}), data=data)
            return fake_response(reply_to(data, A, socket.inet_aton("1.2.3.4")))

        self.patch_post(fake_post)
        dnscheck._exchange_doh(dnscheck.build_query("www.example.com", "A", 42), self.RESOLVER)
        self.assertEqual(seen["url"], self.RESOLVER.doh)
        self.assertEqual(seen["headers"]["Content-Type"], "application/dns-message")
        self.assertEqual(struct.unpack("!H", seen["data"][:2])[0], 42)

    def test_resolver_without_doh_keeps_the_udp_error(self):
        resolver = dnscheck.Resolver("114.114.114.114", "114 DNS")
        udp_fails = mock.patch.object(
            dnscheck, "_exchange_udp",
            side_effect=dnscheck.QueryFailed("查询超时（114.114.114.114）"))
        with udp_fails, self.assertRaises(dnscheck.QueryFailed) as caught:
            dnscheck.query("www.example.com", "A", resolver)
        self.assertIn("114", str(caught.exception))

    def test_https_failure_replaces_the_udp_error(self):
        def fake_post(*_args, **_kwargs):
            raise requests.exceptions.SSLError("SSL: UNEXPECTED_EOF_WHILE_READING")
        self.patch_post(fake_post)
        udp_fails = mock.patch.object(dnscheck, "_exchange_udp",
                                      side_effect=dnscheck.QueryFailed("查询超时"))
        with udp_fails, self.assertRaises(dnscheck.QueryFailed) as caught:
            dnscheck.query("www.example.com", "A", self.RESOLVER)
        self.assertIn("HTTPS 握手失败", str(caught.exception))

    def test_proxy_failure_names_the_proxy(self):
        def fake_post(*_args, **_kwargs):
            raise requests.exceptions.ProxyError("Cannot connect to proxy")
        self.patch_post(fake_post)
        packet = dnscheck.build_query("a.com", "A", 1)
        proxy = mock.patch.object(dnscheck, "system_proxy", return_value="127.0.0.1:10808")
        with proxy, self.assertRaises(dnscheck.QueryFailed) as caught:
            dnscheck._exchange_doh(packet, self.RESOLVER)
        self.assertIn("127.0.0.1:10808", str(caught.exception))

    def test_timeout_has_its_own_wording(self):
        def fake_post(*_args, **_kwargs):
            raise requests.exceptions.Timeout("read timed out")
        self.patch_post(fake_post)
        packet = dnscheck.build_query("a.com", "A", 1)
        with self.assertRaises(dnscheck.QueryFailed) as caught:
            dnscheck._exchange_doh(packet, self.RESOLVER)
        self.assertIn("HTTPS 查询超时", str(caught.exception))

    def test_non_200_is_reported(self):
        self.patch_post(lambda *_args, **_kwargs: fake_response(status_code=502))
        packet = dnscheck.build_query("a.com", "A", 1)
        with self.assertRaises(dnscheck.QueryFailed) as caught:
            dnscheck._exchange_doh(packet, self.RESOLVER)
        self.assertIn("502", str(caught.exception))

    def test_check_records_marks_which_rows_came_over_https(self):
        self.patched_post_that_answers()
        with mock.patch.object(dnscheck, "_exchange_udp",
                               side_effect=dnscheck.QueryFailed("查询超时")):
            report = dnscheck.check_records([record()], resolvers=(self.RESOLVER,))
        self.assertEqual(report.results[0].transport, "doh")
        self.assertEqual(report.verdict, "ok")

    def test_busy_doh_slots_fail_fast_without_starting_a_request(self):
        slots = threading.BoundedSemaphore(1)
        self.assertTrue(slots.acquire(blocking=False))
        self.addCleanup(slots.release)
        packet = dnscheck.build_query("a.com", "A", 1)
        with mock.patch.object(dnscheck, "_DOH_SLOTS", slots), \
                mock.patch.object(dnscheck, "DOH_WAIT", 0.0), \
                mock.patch.object(requests, "post") as post, \
                self.assertRaises(dnscheck.QueryFailed) as caught:
            dnscheck._exchange_doh(packet, self.RESOLVER)
        self.assertIn("繁忙", str(caught.exception))
        post.assert_not_called()

    def test_busy_doh_slots_do_not_trip_the_breaker(self):
        slots = threading.BoundedSemaphore(1)
        self.assertTrue(slots.acquire(blocking=False))
        self.addCleanup(slots.release)
        records = [record() for _ in range(5)]
        with mock.patch.object(dnscheck, "_DOH_SLOTS", slots), \
                mock.patch.object(dnscheck, "DOH_WAIT", 0.0), \
                mock.patch.object(dnscheck, "_exchange_udp",
                                  side_effect=dnscheck.QueryFailed("udp blocked")), \
                mock.patch.object(requests, "post") as post:
            report = dnscheck.check_records(records, resolvers=(self.RESOLVER,), workers=1)
        self.assertTrue(all(item.attempted for item in report.results))
        self.assertTrue(all("繁忙" in item.message for item in report.results))
        self.assertEqual(post.call_count, 0)

    def test_doh_slot_is_released_after_a_completed_request(self):
        slots = threading.BoundedSemaphore(1)
        packet = dnscheck.build_query("a.com", "A", 1)

        def fake_post(url, data=None, headers=None, timeout=None):
            return fake_response(reply_to(data, A, socket.inet_aton("1.2.3.4")))

        with mock.patch.object(dnscheck, "_DOH_SLOTS", slots), \
                mock.patch.object(requests, "post", side_effect=fake_post):
            dnscheck._exchange_doh(packet, self.RESOLVER)
        self.assertTrue(slots.acquire(blocking=False))
        slots.release()

    def test_doh_slot_is_released_after_a_failed_request(self):
        slots = threading.BoundedSemaphore(1)
        packet = dnscheck.build_query("a.com", "A", 1)
        failure = requests.exceptions.ReadTimeout("read timed out")
        with mock.patch.object(dnscheck, "_DOH_SLOTS", slots), \
                mock.patch.object(requests, "post", side_effect=failure), \
                self.assertRaises(dnscheck.QueryFailed):
            dnscheck._exchange_doh(packet, self.RESOLVER)
        self.assertTrue(slots.acquire(blocking=False))
        slots.release()

    def test_truncated_udp_falls_back_to_doh_when_tcp_fails(self):
        answer = dnscheck.Answer(truncated=True)
        with mock.patch.object(dnscheck, "_exchange_udp", return_value=answer), \
                mock.patch.object(dnscheck, "_exchange_tcp",
                                  side_effect=dnscheck.QueryFailed("tcp blocked")), \
                mock.patch.object(dnscheck, "_exchange_doh",
                                  return_value=dnscheck.Answer(["1.2.3.4"], 60,
                                                               transport="doh")) as doh:
            result = dnscheck.query("www.example.com", "A", self.RESOLVER)
        self.assertEqual((result.values, result.transport), (["1.2.3.4"], "doh"))
        doh.assert_called_once()


class ProxyDisplayTest(unittest.TestCase):
    def test_system_proxy_hides_credentials(self):
        with mock.patch.object(dnscheck, "getproxies", return_value={
                "https": "http://alice:supersecret@127.0.0.1:8080"}):
            shown = dnscheck.system_proxy()
        self.assertEqual(shown, "http://127.0.0.1:8080")
        self.assertNotIn("alice", shown)
        self.assertNotIn("supersecret", shown)

    def test_system_proxy_without_credentials_is_unchanged(self):
        with mock.patch.object(dnscheck, "getproxies", return_value={
                "https": "http://127.0.0.1:8080"}):
            self.assertEqual(dnscheck.system_proxy(), "http://127.0.0.1:8080")


class RulesTest(unittest.TestCase):
    """离线检查：不看网络，只看记录本身和同域名的其它记录。"""

    def test_root_cname_is_flagged(self):
        apex = DNSRecord("1", "example.com", "@", "CNAME", "target.example.net")
        found = dnscheck.check_rules([apex], [apex])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].status, "bad")
        self.assertIsNone(found[0].resolver)

    def test_cname_conflict_looks_at_the_whole_domain(self):
        cname = DNSRecord("1", "example.com", "www", "CNAME", "target.example.net")
        other = DNSRecord("2", "example.com", "www", "A", "1.2.3.4")
        found = dnscheck.check_rules([cname], [cname, other])
        self.assertEqual(len(found), 1)
        self.assertIn("A", found[0].message)

    def test_lone_cname_is_fine(self):
        cname = DNSRecord("1", "example.com", "www", "CNAME", "target.example.net")
        self.assertEqual(dnscheck.check_rules([cname], [cname]), [])

    def test_broken_ip_is_flagged(self):
        bad = DNSRecord("1", "example.com", "www", "A", "300.1.1.1")
        found = dnscheck.check_rules([bad], [bad])
        self.assertEqual([item.status for item in found], ["bad"])

    def test_null_mx_is_valid(self):
        null_mx = DNSRecord("1", "example.com", "@", "MX", ".", priority=0)
        self.assertEqual(dnscheck.check_rules([null_mx], [null_mx]), [])

    def test_null_mx_requires_priority_zero(self):
        bad = DNSRecord("1", "example.com", "@", "MX", ".", priority=10)
        found = dnscheck.check_rules([bad], [bad])
        self.assertEqual([item.status for item in found], ["bad"])

    def test_wrong_ip_family_is_flagged(self):
        for rtype, value in (("A", "2001:db8::1"), ("AAAA", "1.2.3.4")):
            with self.subTest(rtype=rtype):
                bad = DNSRecord("1", "example.com", "www", rtype, value)
                found = dnscheck.check_rules([bad], [bad])
                self.assertEqual([item.status for item in found], ["bad"])

    def test_cname_value_must_look_like_a_hostname(self):
        bad = DNSRecord("1", "example.com", "www", "CNAME", "https://a.example.net")
        self.assertTrue(dnscheck.check_rules([bad], [bad]))

    def test_line_without_default_is_a_warning(self):
        telecom = DNSRecord("1", "example.com", "www", "A", "1.2.3.4", line="电信")
        found = dnscheck.check_rules([telecom], [telecom])
        self.assertEqual([item.status for item in found], ["warn"])

    def test_default_line_is_not_flagged(self):
        record_ = DNSRecord("1", "example.com", "www", "A", "1.2.3.4", line="电信")
        fallback = DNSRecord("2", "example.com", "www", "A", "5.6.7.8")
        self.assertEqual(dnscheck.check_rules([record_], [record_, fallback]), [])

    def test_paused_default_line_does_not_cover_missing_default(self):
        telecom = DNSRecord("1", "example.com", "www", "A", "1.2.3.4", line="电信")
        paused_default = DNSRecord("2", "example.com", "www", "A", "5.6.7.8",
                                   status="Disable")
        found = dnscheck.check_rules([telecom], [telecom, paused_default])
        self.assertEqual([item.status for item in found], ["warn"])


class StreamAndGuardTest(unittest.TestCase):
    def setUp(self):
        self.servers = (dnscheck.RESOLVERS[0], dnscheck.RESOLVERS[3])

    def test_on_result_streams_every_row(self):
        with mock.patch.object(dnscheck, "query", side_effect=fake_query):
            seen: list[dnscheck.CheckResult] = []
            report = dnscheck.check_records([record()], resolvers=self.servers,
                                            on_result=seen.append)
        self.assertEqual(len(seen), len(report.results) + len(report.rules))

    def test_rules_arrive_before_any_network_result(self):
        cname = DNSRecord("1", "example.com", "@", "CNAME", "target.example.net")
        seen: list[dnscheck.CheckResult] = []
        with mock.patch.object(dnscheck, "query", side_effect=fake_query):
            dnscheck.check_records([cname], resolvers=self.servers, on_result=seen.append)
        self.assertIsNone(seen[0].resolver)          # 第一条就是配置检查

    def test_repeated_failures_trip_the_breaker(self):
        seen: list[str] = []

        def failing(name, rtype, resolver, timeout=dnscheck.DEFAULT_TIMEOUT):
            seen.append(rtype)
            raise dnscheck.QueryFailed("查询超时")

        with mock.patch.object(dnscheck, "query", side_effect=failing):
            # 单线程才能保证「第二条一定排在第一条后面」，否则两个线程会同时失败
            report = dnscheck.check_records([record() for _ in range(5)],
                                             resolvers=(self.servers[0],), workers=1)
        self.assertEqual(len(report.results), 5)
        self.assertEqual({item.status for item in report.results}, {"error"})
        threshold = dnscheck._RetryGuard.FAILURE_THRESHOLD
        self.assertEqual(seen.count("A"), threshold)
        self.assertEqual(sum(item.attempted for item in report.results), threshold)
        self.assertEqual(report.failed_queries, threshold)

    def test_transient_failure_does_not_short_circuit_later_records(self):
        seen: list[str] = []

        def flaky(name, rtype, resolver, timeout=dnscheck.DEFAULT_TIMEOUT):
            if rtype == "NS":
                return dnscheck.Answer(["ns1.example.com"])
            seen.append(rtype)
            if len(seen) == 1:
                raise dnscheck.QueryFailed("HTTP 429")
            return dnscheck.Answer(["1.2.3.4"], ttl=60)

        with mock.patch.object(dnscheck, "query", side_effect=flaky):
            report = dnscheck.check_records([record() for _ in range(4)],
                                             resolvers=(self.servers[0],), workers=1)
        self.assertEqual([item.status for item in report.results],
                         ["error", "ok", "ok", "ok"])
        self.assertEqual(len(seen), 4)
        self.assertEqual(report.failed_queries, 1)
        self.assertTrue(all(item.attempted for item in report.results))

    def test_success_breaks_the_failure_streak(self):
        seen: list[int] = []

        def alternating(name, rtype, resolver, timeout=dnscheck.DEFAULT_TIMEOUT):
            if rtype == "NS":
                return dnscheck.Answer(["ns1.example.com"])
            index = len(seen)
            seen.append(index)
            if index % 2 == 0:
                raise dnscheck.QueryFailed("temporary")
            return dnscheck.Answer(["1.2.3.4"], ttl=60)

        with mock.patch.object(dnscheck, "query", side_effect=alternating):
            report = dnscheck.check_records([record() for _ in range(6)],
                                             resolvers=(self.servers[0],), workers=1)
        self.assertEqual([item.status for item in report.results],
                         ["error", "ok", "error", "ok", "error", "ok"])
        self.assertEqual(len(seen), 6)
        self.assertTrue(all(item.attempted for item in report.results))

    def test_late_success_revives_the_breaker(self):
        # 复现报告里的并发场景：3 条先失败触发熔断，首条随后成功返回，
        # 后面尚未开始的记录不能被一直跳过
        failed = threading.Event()
        failures: list[str] = []
        seen: list[str] = []

        def fake(name, rtype, resolver, timeout=dnscheck.DEFAULT_TIMEOUT):
            if rtype == "NS":
                return dnscheck.Answer(["ns1.example.com"])
            seen.append(name)
            if name == "h0.example.com":
                self.assertTrue(failed.wait(2))
                return dnscheck.Answer(["1.2.3.4"], 60)
            if name in ("h1.example.com", "h2.example.com", "h3.example.com"):
                failures.append(name)
                if len(failures) == 3:
                    failed.set()
                raise dnscheck.QueryFailed("temporary")
            return dnscheck.Answer(["1.2.3.4"], 60)

        records = [DNSRecord(f"r{i}", "example.com", f"h{i}", "A", "1.2.3.4")
                   for i in range(8)]
        with mock.patch.object(dnscheck, "query", side_effect=fake):
            report = dnscheck.check_records(records, resolvers=(self.servers[0],), workers=4)
        self.assertEqual([item.record.rr for item in report.results if item.attempted],
                         ["h0", "h1", "h2", "h3", "h4", "h5", "h6", "h7"])
        self.assertEqual([item.status for item in report.results],
                         ["ok", "error", "error", "error", "ok", "ok", "ok", "ok"])

    def test_cancel_stops_queued_queries(self):
        cancel = threading.Event()
        seen: list[str] = []

        def fake(name, rtype, resolver, timeout=dnscheck.DEFAULT_TIMEOUT):
            if rtype == "NS":
                return dnscheck.Answer(["ns1.example.com"])
            seen.append(name)
            cancel.set()
            return dnscheck.Answer(["1.2.3.4"], 60)

        records = [DNSRecord(f"r{i}", "example.com", f"h{i}", "A", "1.2.3.4")
                   for i in range(5)]
        with mock.patch.object(dnscheck, "query", side_effect=fake):
            report = dnscheck.check_records(records, resolvers=(self.servers[0],),
                                            workers=1, cancel=cancel)
        self.assertEqual(seen, ["h0.example.com"])
        self.assertEqual(report.nameservers, [])

    def test_domain_records_are_what_conflicts_are_judged_against(self):
        cname = DNSRecord("1", "example.com", "www", "CNAME", "target.example.net")
        other = DNSRecord("2", "example.com", "www", "A", "1.2.3.4")
        with mock.patch.object(dnscheck, "query", side_effect=fake_query):
            report = dnscheck.check_records([cname], resolvers=(self.servers[0],),
                                            domain_records=[cname, other])
        self.assertTrue(report.rules)


class UdpRetryTest(unittest.TestCase):
    """单包丢失很常见：超时重发一次，连不上就别重发。"""

    RESOLVER = dnscheck.RESOLVERS[2]        # 114：没有 DoH，不会掩盖 UDP 的行为

    def test_timeout_is_retried_once(self):
        calls: list[str] = []

        def flaky(packet_, address, timeout):
            calls.append(address)
            if len(calls) == 1:
                raise TimeoutError("timed out")
            return reply_to(packet_, A, socket.inet_aton("1.2.3.4"))

        with mock.patch.object(dnscheck, "_udp_once", side_effect=flaky):
            answer = dnscheck.query("www.example.com", "A", self.RESOLVER)
        self.assertEqual(answer.values, ["1.2.3.4"])
        self.assertEqual(len(calls), 2)

    def test_refused_connection_is_not_retried(self):
        calls: list[str] = []

        def refused(packet_, address, timeout):
            calls.append(address)
            raise ConnectionRefusedError("refused")

        failing = mock.patch.object(dnscheck, "_udp_once", side_effect=refused)
        with failing, self.assertRaises(dnscheck.QueryFailed) as caught:
            dnscheck.query("www.example.com", "A", self.RESOLVER)
        self.assertEqual(len(calls), 1)
        self.assertIn("连不上", str(caught.exception))

    def test_giving_up_after_both_attempts(self):
        timeouts = mock.patch.object(dnscheck, "_udp_once",
                                     side_effect=TimeoutError("timed out"))
        with timeouts, self.assertRaises(dnscheck.QueryFailed) as caught:
            dnscheck.query("www.example.com", "A", self.RESOLVER)
        self.assertIn("查询超时", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
