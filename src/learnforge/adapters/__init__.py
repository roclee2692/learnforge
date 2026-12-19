"""外部 Harness 适配清单与同步桥（不 Fork、不重写 Agent 运行时）。"""
from .sync import HOSTS, build_config, main

__all__ = ["HOSTS", "build_config", "main"]
