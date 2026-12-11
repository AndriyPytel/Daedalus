"""
Level 2 -- the Arch view provider of a restored proxy is found by the proxy's MRO, so a scan's `RoomSpace` (a subclass of `ArchSpace._Space` living in `core.scan`) gets `_ViewProviderSpace`.
"""
import Arch
import FreeCAD
import pytest

from bridge.arch_view_providers import _view_provider_class
from core import scan

pytestmark = pytest.mark.freecad


@pytest.fixture
def document():
    doc = FreeCAD.newDocument("Plain")
    yield doc
    FreeCAD.closeDocument(doc.Name)


def test_a_scan_room_space_gets_the_space_view_provider(document):
    space = Arch.makeSpace()
    space.Proxy = scan.RoomSpace(space)

    assert _view_provider_class(space.Proxy).__name__ == "_ViewProviderSpace"


def test_a_wall_gets_the_wall_view_provider(document):
    assert _view_provider_class(Arch.makeWall(length=1000, width=200, height=2000).Proxy).__name__ == "_ViewProviderWall"
