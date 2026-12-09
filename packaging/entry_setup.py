import sys

if "--selftest" in sys.argv:  # CI: жиналған .exe ішінде барлық модуль бар ма
    try:
        import synyp_agent.setup  # noqa: F401
        import synyp.hub  # noqa: F401
        from synyp.auth import derive_keys
        derive_keys("selftest", "selftest")
    except Exception:
        sys.exit(3)
    sys.exit(0)

from synyp_agent.setup import main  # noqa: E402

sys.exit(main())
