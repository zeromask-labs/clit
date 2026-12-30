"""Minimal loopback MTProto peer. Telethon is used only as a binary codec."""
from base64 import b64encode
from hashlib import sha256
import json
import os
from struct import pack, unpack, unpack_from

from telethon.crypto import AES, AuthKey
from telethon.extensions import BinaryReader
from telethon.network.mtprotostate import MTProtoState
from telethon.tl import functions as fn, types
from telethon.tl.core import RpcResult

CHANNEL = 1234567890
CHAT = str(-1000000000000 - CHANNEL)
CHUNK = 512 * 1024
DOCUMENT = b"A" * CHUNK + b"last part"
MEDIA_ID = 12345678901


class LoopbackDC:
    def __init__(self, profile, address):
        self.key = os.urandom(256)
        self.key_id = pack("<Q", AuthKey(self.key).key_id)
        self.uploads = []
        self.album_captions = []
        self.offsets = []
        self.download = "normal"
        # This synthetic profile exists only in the test's temporary directory.
        profile.mkdir(mode=0o700)
        account = {"user_id": 42, "app_id": 1, "app_hash": "offline"}
        session = {"Version": 1, "Data": {
            "DC": 99, "Addr": "%s:%d" % address,
            "AuthKey": b64encode(self.key).decode(), "AuthKeyID": b64encode(self.key_id).decode(),
        }}
        (profile / "account.json").write_text(json.dumps(account))
        (profile / "session.json").write_text(json.dumps(session))

    def serve(self, server):
        conn, _ = server.accept()
        with conn, conn.makefile("rb") as stream:
            conn.settimeout(15)
            assert stream.read(4) == b"\xee" * 4
            while header := stream.read(4):
                frame = stream.read(unpack("<I", header)[0])
                assert frame[:8] == self.key_id
                key, iv = MTProtoState._calc_key(self.key, frame[8:24], client=True)
                plain = AES.decrypt_ige(frame[24:], key, iv)
                assert frame[8:24] == sha256(self.key[88:120] + plain).digest()[8:24]
                salt, session, request_id, _, size = unpack_from("<qqqii", plain)
                query = BinaryReader(plain[32:32 + size]).tgread_object()
                if isinstance(query, fn.InvokeWithLayerRequest):
                    query = query.query.query
                body = pack("<Iq", RpcResult.CONSTRUCTOR_ID, request_id) + self.reply(query)
                reply = pack("<qqqii", salt, session, request_id + 1, 0, len(body)) + body
                reply += os.urandom(16 + (-len(reply) % 16))
                msg_key = sha256(self.key[96:128] + reply).digest()[8:24]
                key, iv = MTProtoState._calc_key(self.key, msg_key, client=False)
                packet = self.key_id + msg_key + AES.encrypt_ige(reply, key, iv)
                conn.sendall(pack("<I", len(packet)) + packet)

    def reply(self, query):
        if isinstance(query, fn.users.GetUsersRequest):
            return pack("<II", 0x1cb5c415, 1) + bytes(types.User(42, is_self=True))
        if isinstance(query, fn.updates.GetStateRequest):
            return bytes(types.updates.State(1, 1, 1, 1, 0))
        if isinstance(query, fn.contacts.ResolveUsernameRequest):
            chat = types.Channel(CHANNEL, "Local", types.ChatPhotoEmpty(), 1, broadcast=True)
            return bytes(types.contacts.ResolvedPeer(types.PeerChannel(CHANNEL), [chat], []))
        if isinstance(query, fn.messages.GetHistoryRequest):
            post = types.Message(101, types.PeerChannel(CHANNEL), date=1, message="history")
            return bytes(types.messages.Messages([post], [], [], []))
        if isinstance(query, fn.channels.GetMessagesRequest):
            doc = types.Document(MEDIA_ID, 1, b"", 1, "text/plain", len(DOCUMENT), 99, [])
            posts = [types.Message(item.id, types.PeerChannel(CHANNEL), date=1, message="",
                                   media=types.MessageMediaDocument(document=doc)) for item in query.id]
            return bytes(types.messages.Messages(posts, [], [], []))
        if isinstance(query, fn.upload.SaveFilePartRequest):
            self.uploads.append(query.bytes)
            return pack("<I", 0x997275b5)  # boolTrue
        if isinstance(query, fn.messages.SendMediaRequest):
            return bytes(types.UpdateShortSentMessage(21, 1, 1, 1))
        if isinstance(query, fn.messages.UploadMediaRequest):
            photo = types.Photo(len(self.uploads), 1, b"", 1, [], 99)
            return bytes(types.MessageMediaPhoto(photo=photo))
        if isinstance(query, fn.messages.SendMultiMediaRequest):
            self.album_captions = [item.message for item in query.multi_media]
            updates = [types.UpdateMessageID(i, item.random_id)
                       for i, item in enumerate(query.multi_media, 21)]
            return bytes(types.Updates(updates, [], [], 1, 1))
        if isinstance(query, fn.upload.GetFileRequest):
            self.offsets.append(query.offset)
            data = DOCUMENT[query.offset:query.offset + query.limit]
            if self.download == "retry":
                if query.offset == 0:
                    data = b"B" * CHUNK
                else:
                    # Replay on this same loopback connection, never dial a real DC.
                    self.download = "normal"
                    return bytes(types.RpcError(303, "FILE_MIGRATE_99"))
            if self.download == "short" and query.offset:
                data = data[:-1]
            return bytes(types.upload.File(types.storage.FileUnknown(), 0, data))
        raise AssertionError(f"unexpected RPC {type(query)}")
