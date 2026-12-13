from __future__ import annotations

import struct
import unittest
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from run_mstock_feed import feed_health_status
from scanner.live.mstock_typea import (
    MStockAPIError,
    MStockTypeAClient,
    MStockTypeACredentials,
    build_equity_token_map,
    build_index_futures_tokens,
    build_index_spot_tokens,
    parse_mstock_binary_frame,
)


def packet_frame(*packets: bytes) -> bytes:
    return struct.pack(">H", len(packets)) + b"".join(
        struct.pack(">H", len(packet)) + packet for packet in packets
    )


class FakeResponse:
    def __init__(self, payload, status_code=200, content=b""):
        self._payload = payload
        self.status_code = status_code
        self.content = content

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeHTTPSession:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self.responses.pop(0)

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return self.responses.pop(0)


class MStockTypeAClientTests(unittest.TestCase):

    def test_totp_authentication_uses_current_mobile_code_without_seed(self):
        http = FakeHTTPSession([
            FakeResponse({
                "status": "success",
                "data": {"access_token": "test-totp-token", "user_id": "client"},
            }),
        ])
        credentials = MStockTypeACredentials("test-api-key", auth_mode="TOTP")
        client = MStockTypeAClient(credentials, http_session=http)

        session = client.authenticate(otp_provider=lambda: "123456")

        self.assertEqual(session.access_token, "test-totp-token")
        self.assertEqual(len(http.calls), 1)
        self.assertTrue(http.calls[0][1].endswith("/session/verifytotp"))
        self.assertEqual(http.calls[0][2]["data"], {
            "api_key": "test-api-key",
            "totp": "123456",
        })
        self.assertNotIn("123456", repr(credentials))
        self.assertFalse(hasattr(credentials, "totp_secret"))

    def test_totp_authentication_does_not_retry_api_key_403(self):
        http = FakeHTTPSession([
            FakeResponse({
                "status": "error",
                "message": "Request rejected",
                "error_type": "APIKeyException",
            }, status_code=403),
        ])
        credentials = MStockTypeACredentials("test-api-key", auth_mode="TOTP")
        client = MStockTypeAClient(credentials, http_session=http)
        codes = iter(["123456", "654321"])

        with self.assertRaisesRegex(MStockAPIError, "rejected the API key"):
            client.authenticate(otp_provider=lambda: next(codes))

        self.assertEqual(len(http.calls), 1)
        self.assertEqual(http.calls[0][2]["data"]["totp"], "123456")

    def test_totp_authentication_reprompts_after_expired_code(self):
        http = FakeHTTPSession([
            FakeResponse({"status": "error", "message": "Invalid TOTP"}, status_code=400),
            FakeResponse({"status": "success", "data": {"access_token": "fresh-token"}}),
        ])
        credentials = MStockTypeACredentials("test-api-key", auth_mode="TOTP")
        client = MStockTypeAClient(credentials, http_session=http)
        codes = iter(["111111", "222222"])

        session = client.authenticate(otp_provider=lambda: next(codes))

        self.assertEqual(session.access_token, "fresh-token")
        self.assertEqual(len(http.calls), 2)
        self.assertEqual(http.calls[0][2]["data"]["totp"], "111111")
        self.assertEqual(http.calls[1][2]["data"]["totp"], "222222")

    def test_totp_authentication_rejects_non_six_digit_code_before_request(self):
        http = FakeHTTPSession([])
        client = MStockTypeAClient(
            MStockTypeACredentials("test-api-key", auth_mode="TOTP"),
            http_session=http,
        )

        with self.assertRaisesRegex(MStockAPIError, "six-digit"):
            client.authenticate(otp_provider=lambda: "12AB56")

        self.assertEqual(http.calls, [])

    def test_sms_authentication_uses_type_a_login_then_session_token(self):
        http = FakeHTTPSession([
            FakeResponse({"status": "success", "data": {"cid": "client"}}),
            FakeResponse({
                "status": "success",
                "data": {"access_token": "test-access-token", "user_id": "client"},
            }),
        ])
        creds = MStockTypeACredentials("test-api-key", "test-user", "test-password")
        client = MStockTypeAClient(creds, http_session=http)

        session = client.authenticate(otp_provider=lambda: "123456")

        self.assertEqual(session.access_token, "test-access-token")
        self.assertEqual(session.user_id, "client")
        self.assertEqual(len(http.calls), 2)
        self.assertTrue(http.calls[0][1].endswith("/connect/login"))
        self.assertEqual(http.calls[0][2]["data"], {
            "username": "test-user",
            "password": "test-password",
        })
        self.assertTrue(http.calls[1][1].endswith("/session/token"))
        self.assertEqual(http.calls[1][2]["data"], {
            "api_key": "test-api-key",
            "request_token": "123456",
            "checksum": "L",
        })
        self.assertNotIn("test-password", repr(session))

    def test_authentication_rejects_non_numeric_sms_otp(self):
        http = FakeHTTPSession([FakeResponse({"status": "success", "data": {}})])
        client = MStockTypeAClient(
            MStockTypeACredentials("api", "user", "password"),
            http_session=http,
        )
        with self.assertRaisesRegex(MStockAPIError, "numeric"):
            client.authenticate(otp_provider=lambda: "12AB56")
        self.assertEqual(len(http.calls), 1)

    def test_session_expiry_is_bounded_by_midnight_and_twelve_hours(self):
        http = FakeHTTPSession([
            FakeResponse({"status": "success", "data": {}}),
            FakeResponse({"status": "success", "data": {"access_token": "token"}}),
        ])
        client = MStockTypeAClient(
            MStockTypeACredentials("api", "user", "password"),
            http_session=http,
        )
        session = client.authenticate(otp_provider=lambda: "654321")
        self.assertGreater(session.expires_at, datetime.now(timezone.utc))
        local_expiry = session.expires_at.astimezone(ZoneInfo("Asia/Kolkata"))
        next_midnight = datetime.combine(
            datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=1),
            time.min,
            tzinfo=ZoneInfo("Asia/Kolkata"),
        )
        self.assertLessEqual(local_expiry, next_midnight)
        self.assertEqual(local_expiry.tzinfo.key, "Asia/Kolkata")

    def test_websocket_url_contains_encoded_api_key_and_access_token(self):
        http = FakeHTTPSession([
            FakeResponse({"status": "success", "data": {}}),
            FakeResponse({"status": "success", "data": {"access_token": "abc+/="}}),
        ])
        client = MStockTypeAClient(
            MStockTypeACredentials("api/key", "user", "password"),
            http_session=http,
        )
        client.authenticate(otp_provider=lambda: "000001")
        url = client.websocket_url()
        self.assertIn("API_KEY=api%2Fkey", url)
        self.assertIn("ACCESS_TOKEN=abc%2B%2F%3D", url)

    def test_instrument_master_maps_nse_eq_without_confusing_derivatives(self):
        rows = [
            {"exchange": "NSE", "segment": "EQ", "instrument_type": "EQ",
             "tradingsymbol": "INFY", "instrument_token": "1001"},
            {"exchange": "NFO", "segment": "FO", "instrument_type": "OPTIDX",
             "tradingsymbol": "NIFTY26DEC25000CE", "instrument_token": "2001"},
            {"exchange": "NSE", "segment": "EQ", "instrument_type": "EQ",
             "tradingsymbol": "TCS-EQ", "instrument_token": "1002"},
        ]
        mapped, missing = build_equity_token_map(["INFY.NS", "TCS.NS", "MISSING.NS"], rows)
        self.assertEqual(mapped, {"INFY.NS": "1001", "TCS.NS": "1002"})
        self.assertEqual(missing, ["MISSING.NS"])

    def test_ambiguous_equity_symbol_is_not_mapped(self):
        rows = [
            {"exchange": "NSE", "segment": "EQ", "instrument_type": "EQ",
             "tradingsymbol": "INFY", "instrument_token": "1001"},
            {"exchange": "NSE", "segment": "EQ", "instrument_type": "EQ",
             "tradingsymbol": "INFY", "instrument_token": "1999"},
        ]
        mapped, missing = build_equity_token_map(["INFY.NS"], rows)
        self.assertEqual(mapped, {})
        self.assertEqual(missing, ["INFY.NS"])

    def test_index_spot_resolver_includes_vix_only_as_reference(self):
        rows = [
            {"exchange": "NSE", "segment": "INDICES", "instrument_type": "INDEX",
             "tradingsymbol": "NIFTY 50", "instrument_token": "9001"},
            {"exchange": "NSE", "segment": "INDICES", "instrument_type": "INDEX",
             "tradingsymbol": "NIFTY BANK", "instrument_token": "9002"},
            {"exchange": "BSE", "segment": "INDICES", "instrument_type": "INDEX",
             "tradingsymbol": "SENSEX", "instrument_token": "9003"},
            {"exchange": "NSE", "segment": "INDICES", "instrument_type": "INDEX",
             "tradingsymbol": "INDIA VIX", "instrument_token": "9004"},
        ]
        result = build_index_spot_tokens(rows)
        self.assertEqual(result, {
            "NIFTY": "9001",
            "BANKNIFTY": "9002",
            "SENSEX": "9003",
            "INDIA VIX": "9004",
        })

    def test_front_month_futures_include_only_three_supported_indices(self):
        rows = [
            {"exchange": "NFO", "instrument_type": "FUTIDX", "name": "NIFTY",
             "expiry": "31DEC2026", "instrument_token": "8101"},
            {"exchange": "NFO", "instrument_type": "FUTIDX", "name": "NIFTY",
             "expiry": "28JAN2027", "instrument_token": "8102"},
            {"exchange": "NFO", "instrument_type": "FUTIDX", "name": "BANKNIFTY",
             "expiry": "31DEC2026", "instrument_token": "8201"},
            {"exchange": "BFO", "instrument_type": "FUTIDX", "name": "SENSEX",
             "expiry": "31DEC2026", "instrument_token": "8301"},
            {"exchange": "NFO", "instrument_type": "FUTIDX", "name": "INDIA VIX",
             "expiry": "31DEC2026", "instrument_token": "8401"},
        ]
        result = build_index_futures_tokens(rows, as_of=date(2026, 12, 8))
        self.assertEqual(result, {
            "NIFTY FUTURES": "8101",
            "BANKNIFTY FUTURES": "8201",
            "SENSEX FUTURES": "8301",
        })


class MStockBinaryFrameTests(unittest.TestCase):
    def test_decodes_multiple_ltp_packets(self):
        first = struct.pack(">II", 0x00001601, 245678)
        second = struct.pack(">II", 0x00001701, 123450)
        ticks = parse_mstock_binary_frame(packet_frame(first, second))
        self.assertEqual(len(ticks), 2)
        self.assertEqual(ticks[0]["token"], str(0x00001601))
        self.assertEqual(ticks[0]["last_price"], 2456.78)
        self.assertEqual(ticks[1]["last_price"], 1234.5)

    def test_decodes_full_quote_and_market_depth(self):
        packet = bytearray(200)
        struct.pack_into(">I", packet, 0, 0x00001602)
        struct.pack_into(">I", packet, 4, 123456)
        struct.pack_into(">I", packet, 8, 15)
        struct.pack_into(">I", packet, 16, 1234567)
        struct.pack_into(">I", packet, 28, 120000)
        struct.pack_into(">I", packet, 32, 124000)
        struct.pack_into(">I", packet, 36, 119000)
        struct.pack_into(">I", packet, 40, 121000)
        struct.pack_into(">I", packet, 48, 456789)
        struct.pack_into(">I", packet, 60, 1450000000)
        struct.pack_into(">I", packet, 64, 200)
        struct.pack_into(">I", packet, 68, 123400)
        struct.pack_into(">H", packet, 72, 3)
        struct.pack_into(">I", packet, 124, 300)
        struct.pack_into(">I", packet, 128, 123500)
        struct.pack_into(">H", packet, 132, 4)
        ticks = parse_mstock_binary_frame(packet_frame(bytes(packet)))
        self.assertEqual(len(ticks), 1)
        tick = ticks[0]
        self.assertEqual(tick["mode"], "full")
        self.assertEqual(tick["last_price"], 1234.56)
        self.assertEqual(tick["volume_traded"], 1234567)
        self.assertEqual(tick["open_interest_raw"], 456789)
        self.assertEqual(tick["depth"]["bid"][0]["quantity"], 200)
        self.assertEqual(tick["depth"]["ask"][0]["quantity"], 300)
        self.assertEqual(tick["upper_circuit"], 0.0)

    def test_decodes_index_packet(self):
        packet = bytearray(48)
        struct.pack_into(">I", packet, 0, 0x00000901)
        struct.pack_into(">I", packet, 4, 2500000)
        struct.pack_into(">I", packet, 8, 2510000)
        struct.pack_into(">I", packet, 12, 2490000)
        struct.pack_into(">I", packet, 16, 2480000)
        struct.pack_into(">I", packet, 20, 2470000)
        struct.pack_into(">I", packet, 28, 1450000000)
        ticks = parse_mstock_binary_frame(packet_frame(bytes(packet)))
        self.assertEqual(ticks[0]["mode"], "index")
        self.assertEqual(ticks[0]["last_price"], 25000.0)
        self.assertIsNotNone(ticks[0]["exchange_timestamp_utc"])

    def test_empty_and_short_heartbeat_frames_are_ignored(self):
        self.assertEqual(parse_mstock_binary_frame(b""), [])
        self.assertEqual(parse_mstock_binary_frame(b"\x00\x00"), [])

    def test_invalid_packet_length_is_rejected(self):
        frame = struct.pack(">HHI", 1, 40, 123)
        with self.assertRaisesRegex(MStockAPIError, "packet length"):
            parse_mstock_binary_frame(frame)

    def test_unexpected_trailing_bytes_are_rejected(self):
        frame = packet_frame(struct.pack(">II", 1001, 10000)) + b"\x00"
        with self.assertRaisesRegex(MStockAPIError, "trailing"):
            parse_mstock_binary_frame(frame)


if __name__ == "__main__":
    unittest.main()



class MStockFeedHealthTests(unittest.TestCase):
    def test_connected_socket_requires_recent_exchange_ticks(self):
        now = datetime(2026, 12, 9, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
        self.assertEqual(feed_health_status("CONNECTED", None, now), "WAITING_FOR_TICKS")
        self.assertEqual(
            feed_health_status("CONNECTED", "2026-12-09T09:57:30+05:30", now),
            "STALE",
        )
        self.assertEqual(
            feed_health_status("CONNECTED", "2026-12-09T09:59:30+05:30", now),
            "RECEIVING",
        )

    def test_reconnecting_or_invalid_timestamps_never_report_receiving(self):
        now = datetime(2026, 12, 9, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
        self.assertEqual(feed_health_status("RECONNECTING", None, now), "RECONNECTING")
        self.assertEqual(feed_health_status("CONNECTED", "not-a-time", now), "TIMESTAMP_INVALID")
        self.assertEqual(
            feed_health_status("CONNECTED", "2026-12-09T10:01:00+05:30", now),
            "TIMESTAMP_INVALID",
        )
