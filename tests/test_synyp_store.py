from synyp.store import SynypStore, parse_list
from synyp.wol import magic_packet, normalize_mac


def mk(tmp_path):
    return SynypStore(str(tmp_path / "synyp.json"))


def test_default_rooms_and_lists(tmp_path):
    s = mk(tmp_path)
    assert [r["id"] for r in s.rooms()] == ["1", "2", "3", "4"]
    assert s.rooms()[0]["name"] == "1-кабинет"
    assert "tiktok.com" in s.sites() and "RobloxPlayerBeta.exe" in s.procs()


def test_register_pc_persists_and_moves_room(tmp_path):
    s = mk(tmp_path)
    s.register_pc("PC-01", "1", "aa-bb-cc-dd-ee-01", "10.10.1.21")
    s.register_pc("PC-02", "1", "AA:BB:CC:DD:EE:02", "10.10.1.22")
    s.register_pc("PC-01", "2", "aa-bb-cc-dd-ee-01", "10.10.1.21")
    s2 = mk(tmp_path)
    assert [p["host"] for p in s2.pcs_in("1")] == ["PC-02"]
    assert s2.pcs_in("2")[0]["mac"] == "AA:BB:CC:DD:EE:01"


def test_unknown_room_rejected(tmp_path):
    s = mk(tmp_path)
    assert s.register_pc("PC-09", "7", "", "") is False
    assert s.pcs_in("7") == []


def test_room_passwords(tmp_path):
    s = mk(tmp_path)
    assert s.check_password("1", "x") is False  # құпиясөз қойылмаған
    s.set_room_password("1", "кабинет1")
    assert mk(tmp_path).check_password("1", "кабинет1") is True
    assert s.check_password("1", "қате") is False
    assert s.check_password("2", "кабинет1") is False
    assert "кабинет1" not in (tmp_path / "synyp.json").read_text(encoding="utf-8")


def test_block_flag_and_lists(tmp_path):
    s = mk(tmp_path)
    assert s.block("3") is False
    s.set_block("3", True)
    assert mk(tmp_path).block("3") is True
    s.set_sites(parse_list("https://www.TikTok.com/foryou\nvk.com, roblox.com\n\n"))
    assert s.sites() == ["tiktok.com", "vk.com", "roblox.com"]
    s.set_procs(parse_list("steam.exe\nRoblox"))
    assert s.procs() == ["steam.exe", "Roblox"]


def test_wol_packet():
    assert normalize_mac("aa-bb-cc-dd-ee-ff") == "AA:BB:CC:DD:EE:FF"
    assert normalize_mac("zz") == ""
    p = magic_packet("AA:BB:CC:DD:EE:FF")
    assert len(p) == 102 and p[:6] == b"\xff" * 6 and p[6:12] == bytes.fromhex("aabbccddeeff")


def test_token_generated_once_and_admin_password(tmp_path):
    s = mk(tmp_path)
    t = s.token()
    assert len(t) >= 24 and mk(tmp_path).token() == t
    assert s.check_admin("x") is False
    s.set_admin_password("бас-құпия")
    assert mk(tmp_path).check_admin("бас-құпия") and not s.check_admin("басқа")
