"""Unit tests for BUG-06: remove broken SharePoint reconnect / __delete__ hooks."""

import oeleo.connectors as connectors


def test_shareplum_connection_class_is_gone():
    # SharePlum was replaced by Microsoft Graph (oeleo.sharepoint).
    assert not hasattr(connectors, "SharePointConnection")


def test_connectors_have_no_delete_hooks():
    assert not hasattr(connectors.SSHConnector, "__delete__")
    assert not hasattr(connectors.SharePointConnector, "__delete__")
    assert not hasattr(connectors.LocalConnector, "__delete__")
