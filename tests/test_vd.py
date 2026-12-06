"""VD format selection: Pinterest's HLS audio rendition (acodec unknown) must be merged with the video.
Run:  python tests/test_vd.py"""
import os, sys, tempfile
from pathlib import Path
os.environ["HOME"] = tempfile.mkdtemp(prefix="vgvd")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import vd  # noqa: E402

PIN = [  # yt-dlp 2026.11.23 -J for https://pin.it/6gQ1gq4iS (pinterest.com/pin/1102326446308305319)
    {"format_id": "V_HLSV3_MOBILE-audio1-1", "ext": "mp4", "protocol": "m3u8_native", "vcodec": "none", "acodec": None},
    {"format_id": "V_HLSV3_MOBILE-450", "ext": "mp4", "protocol": "m3u8_native", "vcodec": "avc1.64080D", "acodec": "none", "width": 234, "height": 416, "tbr": 450.7},
    {"format_id": "V_HLSV3_MOBILE-1319", "ext": "mp4", "protocol": "m3u8_native", "vcodec": "avc1.64081F", "acodec": "none", "width": 540, "height": 960, "tbr": 1319.2},
    {"format_id": "V_HLSV3_MOBILE-2400", "ext": "mp4", "protocol": "m3u8_native", "vcodec": "avc1.64081F", "acodec": "none", "width": 720, "height": 1280, "tbr": 2400.3},
]


def test_pinterest_audio():
    opts = vd.build_options({"duration": 14.16, "formats": PIN})
    vids = [o for o in opts if o["kind"] == "video"]
    assert vids[0]["selector"] == "V_HLSV3_MOBILE-2400+V_HLSV3_MOBILE-audio1-1", vids[0]
    assert all(o["selector"].endswith("+V_HLSV3_MOBILE-audio1-1") for o in vids)
    assert any(o["kind"] == "audio" and o["selector"] == "V_HLSV3_MOBILE-audio1-1" for o in opts)
    print("pinterest audio ok")


def test_not_audio():
    # storyboards (acodec none) and unknown non-audio entries never become the audio track
    fs = [{"format_id": "sb0", "ext": "mhtml", "vcodec": "none", "acodec": "none", "format_note": "storyboard"},
          {"format_id": "137", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "width": 1920, "height": 1080, "tbr": 4000},
          {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 129}]
    opts = vd.build_options({"duration": 10, "formats": fs})
    assert opts[0]["selector"] == "137+140" and not vd._is_audio_only(fs[0]) and vd._is_audio_only(fs[2])
    assert not vd._is_audio_only({"format_id": "x", "vcodec": None, "acodec": None, "width": 100, "height": 100})
    assert vd._fix_pinterest("https://www.pinterest.ru/pin/123/") == "https://www.pinterest.com/pin/123/"
    print("not-audio ok")


if __name__ == "__main__":
    test_pinterest_audio()
    test_not_audio()
    print("all ok")
