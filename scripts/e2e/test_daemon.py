from base64 import b64decode
import json

from loopback import CHAT, CHUNK, DOCUMENT, MEDIA_ID


def legacy(cli, op, **options):
    # The Go client serializes a nil []int as null, even on non-page requests.
    archive = dict(Content=False, After=0, IDs=None, MediaID=0, Size=0, Offset=0)
    archive.update(options.pop("archive", {}))
    request = dict(Op="v3/stats " + op, Target=CHAT, Archive=archive, Limit=100,
                   Timeout=10_000_000_000, **options)
    return cli.request(json.dumps(request).encode() + b"\n")


def test_legacy_pages(cli, daemon):
    assert cli("resolve", "@localchannel")["chat"] == int(CHAT)
    for ids in (None, []):
        result = legacy(cli, "posts", archive={"IDs": ids, "Content": True})
        assert result["ok"], result
        assert result["archive_page"]["Posts"][0]["Content"]["Text"] == "history"
    for extra in ({}, {"Archive": None}, {"Archive": {}},
                  {"AlbumFiles": None, "PollAnswers": None, "PollChoices": None}):
        result = cli.request(json.dumps(dict(Op="v3/stats posts", Target=CHAT, **extra)).encode() + b"\n")
        assert result["archive_page"]["Newest"] == 101
    ids = [17, 3, 2147483647]
    posts = legacy(cli, "posts", archive={"IDs": ids})["archive_page"]["Posts"]
    assert [p["ID"] for p in posts] == ids


def test_malformed_requests_and_socket_limits(cli, daemon):
    for fields in [
        '"Archive":false', '"Archive":{"IDs":"5"}', '"Archive":{"IDs":[5,null]}',
        '"Archive":{"IDs":[2147483648]}', '"Archive":{"IDs":null,"IDs":[5]}',
        '"Archive":null,"Archive":{}', '"PollAnswers":[null]', '"PollChoices":[1,"2"]',
        '"PollChoices":[1,null]', '"AlbumFiles":false', '"Archive":{"IDs":[1,"2"]}',
        '"AlbumFiles":[null]', '"AlbumFiles":null,"AlbumFiles":[]', '"PollChoices":{}',
        '"PollAnswers":"text"', '"Silent":null', '"Op":"ping"',
    ]:
        result = cli.request(('{"Op":"ping",' + fields + '}\n').encode())
        assert not result["ok"] and result["error"] == "invalid daemon request", fields
    # Split the opcode and a frame spanning many reads, including the final newline at the limit.
    limit = 256 * 1024
    prefix = b'{"Op":"ping","Future":"'
    frame = prefix + b'x' * (limit - len(prefix) - 3) + b'"}\n'
    assert cli.request(frame[:9], frame[9:-1], frame[-1:])["ok"]
    assert cli.request(frame[:-1] + b" \n")["error"] == "request too large for daemon"
    assert cli("status")["running"]


def test_legacy_download_and_retry(cli, daemon):
    assert cli("resolve", "@localchannel")["chat"] == int(CHAT)
    archive = dict(MediaID=MEDIA_ID, Size=len(DOCUMENT))
    part = legacy(cli, "part", Message=17, archive=archive)
    assert part["ok"], part
    assert b64decode(part["archive_part"]) == DOCUMENT

    path = cli.home / "post.bin"
    daemon.offsets.clear()
    daemon.download = "retry"
    result = legacy(cli, "media", Message=17, Output=str(path), archive={"MediaID": MEDIA_ID})
    assert result["bytes"] == len(DOCUMENT)
    assert daemon.offsets == [0, CHUNK, 0, CHUNK]
    assert path.read_bytes() == DOCUMENT
    assert not list(cli.home.glob(".clit-download-*"))


def test_interrupted_download(cli, daemon):
    assert cli("resolve", "@localchannel")["chat"] == int(CHAT)
    daemon.download = "short"
    path = cli.home / "short.bin"
    cli("download", CHAT, "--message", "17", "--output", path, error="incomplete download")
    assert daemon.offsets == [0, CHUNK]
    assert not path.exists()
    assert not list(cli.home.glob(".clit-download-*"))
