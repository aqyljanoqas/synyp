import sys

if "--selftest" in sys.argv:  # CI: жиналған .exe ішінде барлық модуль бар ма
    try:
        import synyp_agent.user_agent  # noqa: F401
        import synyp.hub  # noqa: F401
        from synyp.auth import derive_keys, hub_sign, hub_verify  # шифрлау кітапханасы да жиналды ма
        _k = derive_keys("selftest", "selftest")
        assert hub_verify(_k["hub_pub"], hub_sign(_k["hub_seed"], "a", "b", "c"), "a", "b", "c")
        import synyp_agent.apps  # noqa: F401
        import synyp_agent.files  # noqa: F401
        from PIL import ImageTk  # noqa: F401
        if sys.platform == "win32":
            import pycaw.pycaw  # noqa: F401
    except Exception:
        sys.exit(3)
    sys.exit(0)

from synyp_agent.user_agent import main  # noqa: E402

sys.exit(main())
