"""Every key the app knows, for the list in Settings → Keyboard shortcuts."""
import sys

_MOD = "Cmd" if sys.platform == "darwin" else "Ctrl"
# (keys, what they do)
SHORTCUTS = [
    ("Space", "Scan now (Scan tab)"),
    ("Enter", "Add the card showing (Scan tab)"),
    (f"{_MOD}+Z", "Undo the last change to the collection (up to 20, one at a time)"),
    (f"{_MOD}+1 to 5", "Scan, Collection, Decks, Lists, Search"),
    (f"{_MOD}+F", "Go to the search box of the tab showing"),
    ("Delete", "Remove the selected cards (collection, scan list, deck)"),
    (f"{_MOD}-click, Shift-click", "Pick several cards"),
    ("Right-click", "More for the selected cards (collection)"),
    ("Double-click", "Add a card to the deck (Decks → Add cards)"),
    ("Mouse wheel, drag", "Zoom into and move the camera picture (advanced settings on)"),
    ("Double-click the picture", "Back to the whole camera picture"),
    ("Esc", "Close a window"),
]
