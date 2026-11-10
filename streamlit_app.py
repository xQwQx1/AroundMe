"""Streamlit 入口。

运行：streamlit run streamlit_app.py

放在项目根目录，是为了让 Streamlit 把项目根加入 sys.path，
页面代码才能 import app 包。
"""

from __future__ import annotations

from app.ui.Home import main

main()
