# -*- coding: utf-8 -*-
"""Ярлык: просмотр ролика живёт внутри скилла (.agents/skills/reels-script/tools/watch.py),
чтобы скилл работал и сам по себе — в облаке ChatGPT. Здесь — та же команда из корня проекта:

  python3 tools/watch.py <ссылка|файл> [--browser chrome] [--start 0 --end 4] [--no-speech]
"""
import os, runpy, sys

SKILL_TOOL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          ".agents", "skills", "reels-script", "tools", "watch.py")
sys.argv[0] = SKILL_TOOL
runpy.run_path(SKILL_TOOL, run_name="__main__")
