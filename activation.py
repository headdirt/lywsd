"""Mi registration protocol state, independent of BLE and CLI output."""

import asyncio
from enum import Enum

from protocol import CH_FE95_AUTH, CH_FE95_STANDARD


class ActivationState(Enum):
    INIT = "init"
    REGISTER_ECHO = "wait_register_echo"
    PUBLIC_REQUEST = "wait_pub_request"
    DEVICE_PUBLIC = "wait_device_public"
    DID_REQUEST = "wait_did_request"
    DID_ACK = "wait_did_ack"
    VERIFY = "verify"
    COMPLETE = "complete"


class ActivationSession:
    def __init__(self, own_public, device_id, derive, send, pause=asyncio.sleep):
        self.own_public = own_public
        self.device_id = device_id
        self.derive = derive
        self.send = send
        self.pause = pause
        self.state = ActivationState.INIT
        self.device_public = b""
        self.generated = None
        self.next_chunk = 1

    @property
    def complete(self):
        return self.state is ActivationState.COMPLETE

    async def start(self):
        await self.send(CH_FE95_AUTH, "a2000000")

    async def register(self):
        await self.send(CH_FE95_AUTH, "15000000")
        self.state = ActivationState.REGISTER_ECHO
        await self.send(CH_FE95_STANDARD, "000000030400")

    async def send_chunks(self, payload):
        for index, offset in enumerate(range(0, len(payload), 18), start=1):
            await self.send(CH_FE95_STANDARD, f"{index:02x}00" + payload[offset : offset + 18].hex())

    async def accept_public_key(self, acknowledgement):
        if len(self.device_public) != 65:
            raise ValueError("device public key must contain 65 bytes")
        self.generated = self.derive(self.device_public, self.device_id)
        await self.send(CH_FE95_STANDARD, acknowledgement)
        await self.send(CH_FE95_STANDARD, "000000000200")
        self.state = ActivationState.DID_REQUEST

    async def handle(self, source, value):
        if source == "auth":
            if value in {"11000000", "13000000"}:
                self.state = ActivationState.COMPLETE
            elif value in {"12000000", "14000000", "e3000000"}:
                raise ValueError(f"activation failed with auth status {value}")
            return

        if value.startswith("00000400"):
            await self.send(CH_FE95_STANDARD, "00000500" + value[8:])
        elif value.startswith("00000401"):
            await self.send(CH_FE95_STANDARD, "00000501" + value[8:])
            await self.pause(0.25)
            await self.start()
        elif value.startswith("0000020001000000"):
            if len(value) > 20:
                self.device_id = bytes.fromhex(value[16:])
            await self.send(CH_FE95_STANDARD, "00000100")
            await self.pause(0.25)
            await self.register()
        elif value in {"000000000100", "000000000200"}:
            await self.send(CH_FE95_STANDARD, "00000101")
        elif value == "010001000000":
            await self.send(CH_FE95_STANDARD, "00000100")
            await self.pause(0.25)
            await self.register()
        elif value == "000000030400":
            await self.send(CH_FE95_STANDARD, "00000101")
            self.state = ActivationState.PUBLIC_REQUEST
        elif self.state is ActivationState.PUBLIC_REQUEST and value == "00000101":
            self.state = ActivationState.DEVICE_PUBLIC
            self.device_public = b""
            self.next_chunk = 1
            await self.send_chunks(self.own_public[1:])
        elif self.state is ActivationState.DEVICE_PUBLIC and value.startswith("00000203"):
            self.device_public = b"\x04" + bytes.fromhex(value[8:])
            await self.accept_public_key("00000300")
        elif self.state is ActivationState.DEVICE_PUBLIC and value[:4] in {"0100", "0200", "0300", "0400"}:
            index = int(value[:2], 16)
            if index != self.next_chunk:
                raise ValueError(f"expected public key chunk {self.next_chunk}, got {index}")
            if index == 1:
                self.device_public = b"\x04"
            self.device_public += bytes.fromhex(value[4:])
            self.next_chunk += 1
            if index == 4:
                await self.accept_public_key("00000100")
        elif self.state is ActivationState.DID_REQUEST and value == "00000101":
            if self.generated is None:
                raise ValueError("device requested encrypted did before key derivation")
            self.state = ActivationState.DID_ACK
            await self.send_chunks(self.generated[2])
        elif self.state is ActivationState.DID_ACK and value == "00000100":
            self.state = ActivationState.VERIFY
            await self.send(CH_FE95_AUTH, "13000000")
