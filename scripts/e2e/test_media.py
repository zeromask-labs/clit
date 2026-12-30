from io import BytesIO
import random

from PIL import Image


def uploaded(cli, daemon, path):
    daemon.uploads.clear()
    assert cli("media", "photo", "me", "--file", path)["sent"] == 21
    return b"".join(daemon.uploads)


def test_orientation_on_upload(cli, daemon):
    # Each letter represents a distinct RGBA pixel. The input rows are ABC / DEF.
    pixels = {c: bytes((ord(c), 12, 34, 128 + ord(c))) for c in "ABCDEF"}
    image = Image.frombytes("RGBA", (3, 2), b"".join(pixels.values()))
    path = cli.home / "asymmetric.tif"
    image.save(path)
    with Image.open(BytesIO(uploaded(cli, daemon, path))) as png:
        assert png.size == image.size and png.tobytes() == image.tobytes()
    for tag, order in enumerate(("ABCDEF", "CBAFED", "FEDCBA", "DEFABC",
                                 "ADBECF", "DAEBFC", "FCEBDA", "CFBEAD"), 1):
        image.save(path, tiffinfo={274: tag})
        with Image.open(BytesIO(uploaded(cli, daemon, path))) as png:
            assert png.format == "PNG" and png.mode == "RGBA"
            assert png.size == ((3, 2) if tag < 5 else (2, 3))
            assert png.tobytes() == b"".join(pixels[c] for c in order), tag

    # A big-endian, 16-bit version of the reported horizontal two-pixel image.
    image = Image.frombytes("I;16B", (2, 1), b"\x12\x34\xab\xcd")
    image.save(path, tiffinfo={274: 6})
    assert path.read_bytes().startswith(b"MM")
    with Image.open(BytesIO(uploaded(cli, daemon, path))) as png:
        assert png.size == (1, 2)
        assert png.convert("L").tobytes() == b"\x12\xab"


def test_photo_preflight_and_passthrough(cli, daemon):
    exif = Image.Exif()
    exif[274] = 6
    for ext in ("jpeg", "png"):
        path = cli.home / f"native.{ext}"
        Image.new("RGB", (20, 1), "red").save(path, exif=exif)
        assert uploaded(cli, daemon, path) == path.read_bytes()

    daemon.uploads.clear()
    bmp = cli.home / "wide.bmp"
    Image.new("RGB", (20000, 1)).save(bmp)
    cli("media", "photo", "me", "--file", bmp, error="photos must be valid JPEG")
    for size in [(21, 1), (5001, 5000)]:
        wide = cli.home / "wide.png"
        Image.new("1", size).save(wide)
        cli("media", "photo", "me", "--file", wide, error="photo dimensions exceed")
    cli("media", "album", "me", "--file", path, "--file", bmp, error="photos must be valid JPEG")
    bad = cli.home / "invalid.tiff"
    Image.new("RGB", (2, 1)).save(bad, tiffinfo={274: 9})
    cli("media", "album", "me", "--file", path, "--file", bad, error="photos must be valid JPEG")
    assert not daemon.uploads


def test_album_caption_only_on_first_photo(cli, daemon):
    first, second = cli.home / "first.png", cli.home / "second.png"
    Image.new("RGB", (2, 2), "red").save(first)
    Image.new("RGB", (2, 2), "blue").save(second)
    caption = "Before and after the renovation"
    result = cli("media", "album", "me", "--file", first, "--file", second, "--text", caption)
    assert result["sent_ids"] == [21, 22]
    assert daemon.album_captions == [caption, ""]


def test_photo_byte_limits(cli, daemon):
    path = cli.home / "noise.tif"
    limit = 10 * 1024 * 1024
    # Equal row halves compress well in TIFF. After rotation the copies are
    # hundreds of rows apart, outside the PNG compressor's sliding window.
    rng = random.Random(42)
    data = b"".join(rng.randbytes(900 * 4) * 2 for _ in range(1600))
    Image.frombytes("RGBA", (1800, 1600), data).save(
        path, compression="tiff_adobe_deflate", tiffinfo={274: 6})
    assert path.stat().st_size <= limit
    cli("media", "photo", "me", "--file", path, error="converted photo exceeds 10 MiB")
    with path.open("ab") as stream:
        stream.truncate(limit + 1)
    cli("media", "photo", "me", "--file", path, error="photos must be valid JPEG")
    assert not daemon.uploads
