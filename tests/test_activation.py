import unittest
from unittest.mock import AsyncMock, Mock

from activation import ActivationSession, ActivationState
from protocol import CH_FE95_AUTH, CH_FE95_STANDARD


class ActivationTests(unittest.IsolatedAsyncioTestCase):
    def session(self):
        send = AsyncMock()
        derive = Mock(return_value=(b"token", b"bind key", bytes(range(23))))
        return ActivationSession(b"\x04" + bytes(range(64)), b"\x00test", derive, send, AsyncMock())

    async def test_fragmented_registration_transcript(self):
        session = self.session()
        await session.start()
        await session.handle("std", "010001000000")
        await session.handle("std", "000000030400")
        await session.handle("std", "00000101")
        public = bytes(range(64))
        for index, offset in enumerate(range(0, 64, 18), 1):
            await session.handle("std", f"{index:02x}00" + public[offset:offset + 18].hex())
        session.derive.assert_called_once_with(b"\x04" + public, b"\x00test")
        self.assertEqual(session.state, ActivationState.DID_REQUEST)
        await session.handle("std", "00000101")
        self.assertEqual(session.state, ActivationState.DID_ACK)
        await session.handle("std", "00000100")
        self.assertEqual(session.state, ActivationState.VERIFY)
        session.send.assert_awaited_with(CH_FE95_AUTH, "13000000")
        await session.handle("auth", "13000000")
        self.assertTrue(session.complete)
        self.assertIn((CH_FE95_STANDARD, "0100" + bytes(range(18)).hex()),
                      [c.args for c in session.send.await_args_list])
        self.assertIn((CH_FE95_STANDARD, "0200" + bytes(range(18, 23)).hex()),
                      [c.args for c in session.send.await_args_list])

    async def test_compact_key_response(self):
        session = self.session()
        session.state = ActivationState.DEVICE_PUBLIC
        await session.handle("std", "00000203" + bytes(range(64)).hex())
        session.derive.assert_called_once()
        self.assertEqual(session.state, ActivationState.DID_REQUEST)
        self.assertEqual(session.send.await_args_list[0].args, (CH_FE95_STANDARD, "00000300"))

    async def test_bad_chunks_do_not_derive_keys(self):
        for packet in ["0200abcd", "00000203abcd"]:
            session = self.session()
            session.state = ActivationState.DEVICE_PUBLIC
            with self.assertRaises(ValueError):
                await session.handle("std", packet)
            session.derive.assert_not_called()

    async def test_failure_status(self):
        session = self.session()
        with self.assertRaisesRegex(ValueError, "auth status"):
            await session.handle("auth", "e3000000")
        self.assertFalse(session.complete)

    async def test_device_id_and_retry(self):
        session = self.session()
        await session.handle("std", "0000020001000000" + b"\x00device".hex())
        self.assertEqual(session.device_id, b"\x00device")
        self.assertEqual(session.state, ActivationState.REGISTER_ECHO)
        await session.handle("std", "00000401abcd")
        self.assertEqual(session.send.await_args_list[-2].args, (CH_FE95_STANDARD, "00000501abcd"))
        session.send.assert_awaited_with(CH_FE95_AUTH, "a2000000")
