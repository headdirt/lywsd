import contextlib
import io
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import lywsd as cli


class CliTests(unittest.TestCase):
    def test_invalid_arguments(self):
        parser = cli.build_parser()
        for argv in [
            ["history", "--count", "-1"],
            ["history", "--count", "0"],
            ["history", "--from-index", "-1"],
            ["history", "--from-index", "4294967296"],
            ["watch", "--seconds", "0"],
            ["watch", "--seconds", "-1"],
            ["scan", "--seconds", "nan"],
            ["adv", "--seconds", "inf"],
        ]:
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                parser.parse_args(argv)
            self.assertEqual(error.exception.code, 2)

    def test_passive_defaults(self):
        args = cli.build_parser().parse_args(["passive", "--bindkey", "00" * 16])
        self.assertTrue(args.summary)
        self.assertIs(args.func, cli.cmd_adv)

    def test_structured_objects_and_unknown_data(self):
        objects, errors = cli.parse_xiaomi_objects(bytes.fromhex("044c00014c040000c841024c0132"))
        self.assertFalse(errors)
        self.assertEqual(objects[0].values, {})
        self.assertEqual(objects[1].values, {"temperature": 25.0})
        self.assertEqual(objects[2].values, {"humidity": 50})
        self.assertIn("temperature=25.0C", cli.format_object(objects[1].values))

    def test_truncated_object(self):
        objects, errors = cli.parse_xiaomi_objects(bytes.fromhex("014c0400"))
        self.assertFalse(objects)
        self.assertEqual(len(errors), 1)

    def test_clear_beacon_status(self):
        info, _payload, errors = cli.parse_mibeacon_payload(bytes.fromhex("4050422501024c0132"))
        self.assertEqual(info["status"], "clear")
        self.assertEqual(info["objects"][0].values, {"humidity": 50})
        self.assertFalse(errors)

    def test_authentication_status_does_not_depend_on_message(self):
        class BadTag(Exception):
            pass

        cipher = SimpleNamespace(decrypt=lambda *args: (_ for _ in ()).throw(BadTag()))
        with patch.object(cli, "AESCCM", return_value=cipher), patch.object(cli, "InvalidTag", BadTag):
            info, payload, _errors = cli.parse_mibeacon_payload(
                bytes.fromhex("48504225010001020304050607"), mac=bytes(6), bindkey=bytes(16)
            )
        self.assertEqual(info["status"], "authentication_failed")
        self.assertIsNone(payload)

    def test_clock_face_uses_clock_timezone(self):
        self.assertEqual(cli.clock_face(1700000000, -4), "2023-11-14 18:13:20 (UTC-4)")
        self.assertEqual(cli.clock_face(1700000000, 14), "2023-11-15 12:13:20 (UTC+14)")

    def test_timezone_warning(self):
        self.assertEqual(cli.timezone_warning(-5, timedelta(hours=-5)), "")
        self.assertIn("1h ahead of", cli.timezone_warning(-4, timedelta(hours=-5)))
        self.assertIn("run set-time", cli.timezone_warning(-4, timedelta(hours=-5)))
        fractional = cli.timezone_warning(5, timedelta(hours=5.5))
        self.assertIn("0.5h behind", fractional)
        self.assertNotIn("run set-time", fractional)


class AsyncCliTests(unittest.IsolatedAsyncioTestCase):
    async def test_find_device_matches_advertised_name(self):
        async def find(match, timeout):
            self.assertEqual(timeout, cli.SCAN_TIMEOUT)
            for name, local in [(None, None), ("Lamp", None), (None, "LYWSD02MMC")]:
                device = SimpleNamespace(name=name)
                if match(device, SimpleNamespace(local_name=local)):
                    return local

        with (
            patch.object(cli, "require_bleak"),
            patch.object(cli, "BleakScanner", SimpleNamespace(find_device_by_filter=find)),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(await cli.find_device("LYWSD02"), "LYWSD02MMC")

    async def test_notify_cleanup_on_body_failure(self):
        client = SimpleNamespace(start_notify=AsyncMock(), stop_notify=AsyncMock())
        with self.assertRaises(ValueError):
            async with cli.notify_session(client, "one", lambda *_: None):
                raise ValueError("write failed")
        client.stop_notify.assert_awaited_once_with("one")

    async def test_second_subscription_failure_cleans_first(self):
        client = SimpleNamespace(start_notify=AsyncMock(side_effect=[None, ValueError("setup failed")]), stop_notify=AsyncMock())
        with self.assertRaises(ValueError):
            async with cli.notify_session(client, "one", lambda *_: None), cli.notify_session(client, "two", lambda *_: None):
                self.fail("body must not run")
        client.stop_notify.assert_awaited_once_with("one")

    async def run_set_time(self, ignore_writes=False):
        # Like the real firmware, only a 5-byte write changes time and timezone.
        state = bytearray(cli.pack_time_payload(int(cli.time.time()) + 66, -4, 0, 0xAA))

        async def write(_uuid, data, response):
            if len(data) == 5 and not ignore_writes:
                state[:5] = data

        client = SimpleNamespace(read_gatt_char=AsyncMock(side_effect=lambda _: bytes(state)), write_gatt_char=write)
        context = AsyncMock()
        context.__aenter__.return_value = client
        context.__aexit__.return_value = False
        out = io.StringIO()
        with (
            patch.object(cli, "resolve_device", AsyncMock(return_value="device")),
            patch.object(cli, "BleakClient", return_value=context),
            contextlib.redirect_stdout(out),
        ):
            await cli.cmd_set_time(SimpleNamespace(tz=-5))
        return cli.parse_time_payload(bytes(state)), out.getvalue()

    async def test_set_time_changes_clock_and_keeps_format(self):
        state, out = await self.run_set_time()
        self.assertEqual((state.timezone, state.format), (-5, 0xAA))
        self.assertAlmostEqual(state.timestamp, cli.time.time(), delta=2)
        self.assertIn("Set time to", out)

    async def test_set_time_reports_ignored_write(self):
        with self.assertRaisesRegex(cli.CliError, "did not accept"):
            await self.run_set_time(ignore_writes=True)

    async def test_format_and_unit_report_ignored_writes(self):
        for command, args, uuid, old, new in [
            (
                cli.cmd_set_time_format,
                SimpleNamespace(format="24"),
                cli.CH_TIME,
                cli.pack_time_payload(1700000000, -5, 0, 0xAA),
                cli.pack_time_payload(1700000000, -5, 0, 0),
            ),
            (cli.cmd_set_unit, SimpleNamespace(unit="C"), cli.CH_UNIT, b"\x01", b"\x00"),
        ]:
            for ignored in (False, True):
                with self.subTest(command=command.__name__, ignored=ignored):
                    state = {uuid: old}

                    async def write(target, data, response, state=state, ignored=ignored):
                        if not ignored:
                            state[target] = data

                    client = SimpleNamespace(read_gatt_char=AsyncMock(side_effect=state.__getitem__), write_gatt_char=write)
                    context = AsyncMock()
                    context.__aenter__.return_value = client
                    context.__aexit__.return_value = False
                    with (
                        patch.object(cli, "resolve_device", AsyncMock(return_value="device")),
                        patch.object(cli, "BleakClient", return_value=context),
                        contextlib.redirect_stdout(io.StringIO()),
                    ):
                        if ignored:
                            with self.assertRaisesRegex(cli.CliError, "did not accept"):
                                await command(args)
                        else:
                            await command(args)
                            self.assertEqual(state[uuid], new)

    def test_fractional_timezone_truncates_toward_zero(self):
        for hours, expected in [(5.5, 5), (-3.5, -3), (-5, -5)]:
            with self.subTest(hours=hours), patch.object(cli, "datetime") as fake:
                fake.now.return_value.astimezone.return_value.utcoffset.return_value = timedelta(hours=hours)
                self.assertEqual(cli.local_tz_offset_hours(), expected)

    async def test_summary_keeps_devices_separate(self):
        class Scanner:
            def __init__(self, callback):
                self.callback = callback

            async def start(self):
                for address, humidity in [("first", 30), ("second", 80)]:
                    self.callback(
                        SimpleNamespace(address=address, name="LYWSD02"),
                        SimpleNamespace(
                            local_name="LYWSD02",
                            rssi=-40,
                            manufacturer_data={},
                            service_uuids=[],
                            service_data={cli.MIJIA_SERVICE: bytes.fromhex("4050422501024c01") + bytes([humidity])},
                        ),
                    )

            async def stop(self):
                pass

        args = cli.build_parser().parse_args(["adv", "--summary", "--seconds", "0.001"])
        out = io.StringIO()
        with (
            patch.object(cli, "require_bleak"),
            patch.object(cli, "BleakScanner", Scanner),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            await cli.cmd_adv(args)
        self.assertIn("Device first:\nlatest 0x4c02: humidity=30.0%", out.getvalue())
        self.assertIn("Device second:\nlatest 0x4c02: humidity=80.0%", out.getvalue())
