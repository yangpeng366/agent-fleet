"""飞书通道自测：发卡片 + 发文本。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fleetlib import Feishu, all_sessions, build_card, load_config

cfg = load_config()
fs = Feishu(cfg)

print("sessions:", len(all_sessions()))
r1 = fs.text("【Agent 舰队】自测：飞书文本通道已通。")
print("text ->", r1)

card = build_card(fs, cfg)
r2 = fs.card(card)
print("card ->", str(r2)[:300])
