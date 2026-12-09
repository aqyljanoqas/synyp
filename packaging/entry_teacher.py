import sys

if "--selftest" in sys.argv:  # CI: жиналған .exe ішінде барлық модуль бар ма
    try:
        import synyp_teacher.app  # noqa: F401
        import synyp.hub  # noqa: F401
        import synyp_teacher.caster  # noqa: F401
        import mss  # noqa: F401
        import pystray  # noqa: F401
    except Exception:
        sys.exit(3)
    sys.exit(0)

from synyp_teacher.app import main  # noqa: E402

sys.exit(main())
