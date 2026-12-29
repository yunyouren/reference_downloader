import json
import pytest
from core.paper_list import parse_paper_list
from batch_download import load_items


def test_titles_keep_commas_and_unicode(tmp_path):
    rows = parse_paper_list("A title, with commas\n中文标题\n")
    assert rows == [{"index": "1", "title": "A title, with commas"}, {"index": "2", "title": "中文标题"}]
    path = tmp_path / "papers.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    assert len(load_items(path)) == 2


def test_excel_chinese_headers():
    rows = parse_paper_list("序号\t年份\t英文论文题目\\\n68\t2021\tExample title\\")
    assert rows == [{"index": "68", "year": "2021", "title": "Example title"}]


def test_no_header_three_columns():
    assert parse_paper_list("68\t2021\tExample")[0]["year"] == "2021"


def test_csv_header():
    assert parse_paper_list('title,year\n"Hello, world",2024')[0]["title"] == "Hello, world"


@pytest.mark.parametrize("text", ["", "title,year", "title,title\nA,B", "title,year\nA", "A\tB", "title,year\n,2024"])
def test_reject_invalid(text):
    with pytest.raises(ValueError):
        parse_paper_list(text)


def test_gui_advanced_roundtrip(tmp_path, monkeypatch):
    import tkinter as tk
    from reference_tool_gui import ReferenceToolGUI
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("No display available")
    root.withdraw()
    try:
        app = ReferenceToolGUI(root)
        assert not app.advanced_visible
        assert all(not w.grid_info() for w in app.advanced_settings_widgets)
        app._toggle_advanced()
        root.update()
        assert all(w.grid_info() for w in app.advanced_settings_widgets)
        app._toggle_advanced()
        assert not app.advanced_visible
        app.lang_var.set("en")
        root.update()
        assert app.paste_button.cget("text") == "Paste paper list"
        from tkinter import ttk
        from tkinter.scrolledtext import ScrolledText
        destination = tmp_path / "pasted.json"
        monkeypatch.setattr(__import__("reference_tool_gui").filedialog, "asksaveasfilename", lambda **kw: str(destination))
        app._paste_papers()
        dialog = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
        editor = next(child for widget in dialog.winfo_children() for child in widget.winfo_children() if isinstance(child, ScrolledText))
        editor.insert("1.0", "Example title, with punctuation")
        button = next(w for w in dialog.winfo_children() if isinstance(w, ttk.Button))
        button.invoke()
        assert app.input_var.get() == str(destination)
        assert load_items(destination)[0]["title"] == "Example title, with punctuation"
    finally:
        root.destroy()
