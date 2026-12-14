def open_drag_weights():
    import sys
    from pathlib import Path
    root = Path(sys._getframe().f_code.co_filename).resolve().parents[1]
    loaded = sys.modules.get('drag_weights.window')
    if loaded and Path(loaded.__file__).resolve().parents[1] != root:
        raise RuntimeError('另一个版本已加载，请重新打开 Max 后再切换拖点权重映射版本。')
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from drag_weights.window import show
    show()


open_drag_weights()
