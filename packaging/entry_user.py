import sys

if "--selftest" in sys.argv:  # CI: жиналған .exe ішінде барлық модуль бар ма
    try:
        import synyp_agent.user_agent  # noqa: F401
        import synyp.hub  # noqa: F401
    except Exception:
        sys.exit(3)
    sys.exit(0)

from synyp_agent.user_agent import main  # noqa: E402

sys.exit(main())
