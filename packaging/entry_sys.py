import sys

if "--selftest" in sys.argv:  # CI: жиналған .exe ішінде барлық модуль бар ма
    try:
        import synyp_agent.sys_agent  # noqa: F401
        import synyp.hub  # noqa: F401
        from synyp.auth import derive_keys, hub_sign, hub_verify  # шифрлау кітапханасы да жиналды ма
        _k = derive_keys("selftest", "selftest")
        assert hub_verify(_k["hub_pub"], hub_sign(_k["hub_seed"], "a", "b", "c"), "a", "b", "c")
    except Exception:
        sys.exit(3)
    sys.exit(0)

from synyp_agent.sys_agent import main  # noqa: E402

sys.exit(main())
