"""YAML 兼容层：有 PyYAML 用 PyYAML，否则用纯标准库受限回退（保障跨解释器实跑）。"""
try:
    import yaml as _yaml
    safe_load = _yaml.safe_load
    safe_dump = _yaml.safe_dump
    YAMLError = _yaml.YAMLError
    BACKEND = "pyyaml"
except ImportError:  # pragma: no cover - 取决于解释器环境
    from ._yaml_fallback import safe_load, safe_dump, YAMLError
    BACKEND = "stdlib-fallback"
