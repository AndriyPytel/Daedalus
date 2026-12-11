"""
Gives the Arch objects of a document saved without a GuiDocument.xml their Arch view providers when FreeCAD restores it in the GUI.
A scan FCStd is saved headless, so its view objects come up with an `int` as `Proxy` and the Arch view providers never attach.
A proxy is an Arch one when any class of its MRO lives in an `Arch*` module: a scan's RoomSpace subclasses `ArchSpace._Space`.
"""
import importlib
import re

import FreeCAD as App
from PySide import QtCore

ARCH_MODULE = re.compile(r"Arch[A-Z]\w*")


def _view_provider_class(proxy):
    for cls in type(proxy).__mro__:
        if ARCH_MODULE.fullmatch(cls.__module__):
            module = importlib.import_module(cls.__module__)
            return next((getattr(module, name) for name in (f"_ViewProvider{proxy.Type}", f"ViewProvider{proxy.Type}") if hasattr(module, name)), None)


def attach(document):
    """Give each Arch object of *document* whose view provider was not restored its Arch view provider, and the visibility saved in its Document.xml."""
    for obj in document.Objects:
        view_object = getattr(obj, "ViewObject", None)
        if view_object is None or not isinstance(getattr(view_object, "Proxy", None), int):
            continue
        view_provider = _view_provider_class(obj.Proxy)
        if view_provider is not None:
            instance = view_provider.__new__(view_provider)
            instance.attach(view_object)
            instance.__init__(view_object)
            if not view_object.DisplayMode:
                modes = view_object.listDisplayModes()
                view_object.DisplayMode = modes
                view_object.DisplayMode = modes[0]
            visible = obj.Visibility
            view_object.Visibility = visible


def _attach_when_restored(name):
    document = App.listDocuments().get(name)
    if document is not None:
        attach(document)


class _Observer:
    """FreeCAD's Python observer has no restore-finished slot; a document is created before its restore runs, which is synchronous, so the next event-loop turn sees it restored."""

    def slotCreatedDocument(self, document):
        QtCore.QTimer.singleShot(0, lambda: _attach_when_restored(document.Name))


_observer = None


def install():
    global _observer
    _observer = _Observer()
    App.addDocumentObserver(_observer)
