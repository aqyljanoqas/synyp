"""synyp.ico белгішесін жасайды (орнатқыштар мен .exe үшін)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from synyp_teacher.app import tray_image  # noqa: E402

out = os.path.join(os.path.dirname(__file__), "synyp.ico")
tray_image().resize((256, 256)).save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print(out)
