from app.core import tracking as tr


def test_normalizers():
    assert tr.normalize_meta(" 123456789012345 ") == "123456789012345"
    assert tr.normalize_meta("12345") == ""
    assert tr.normalize_snap("ABCDEF01-2345-6789-abcd-ef0123456789") == "abcdef01-2345-6789-abcd-ef0123456789"
    assert tr.normalize_snap("nope") == ""
    assert tr.normalize_x("O1ABC") == "o1abc"
    assert tr.normalize_x("<x>") == ""


def test_check_extra():
    html = '<script src="https://connect.facebook.net/en_US/fbevents.js"></script>fbq("init","123456789012345")'
    r = tr.check_extra(html, {"meta": "123456789012345", "snap": "abcdef01-2345-6789-abcd-ef0123456789", "x": ""})
    assert r["meta"] == {"id_found": True, "script_found": True}
    assert r["snap"] == {"id_found": False, "script_found": False}
    assert "x" not in r
