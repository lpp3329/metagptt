#!/bin/bash
python3 -m pip install flask >/dev/null 2>&1 || true
python3 demo_output/app.py
