import sys

if "--selftest" in sys.argv:  # CI: жиналған .exe ішінде барлық модуль бар ма
    try:
        import synyp_teacher.app  # noqa: F401
        import synyp.hub  # noqa: F401
        from synyp.auth import derive_keys, hub_sign, hub_verify  # шифрлау кітапханасы да жиналды ма
        _k = derive_keys("selftest", "selftest")
        assert hub_verify(_k["hub_pub"], hub_sign(_k["hub_seed"], "a", "b", "c"), "a", "b", "c")
        import tempfile
        from synyp_teacher.tlscert import ensure_cert
        with tempfile.TemporaryDirectory() as _d:
            ensure_cert(_d)
        import synyp_teacher.caster  # noqa: F401
        import mss  # noqa: F401
        import pystray  # noqa: F401
    except Exception:
        sys.exit(3)
    sys.exit(0)

from synyp_teacher.app import main  # noqa: E402

sys.exit(main())
