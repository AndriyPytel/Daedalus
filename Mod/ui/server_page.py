"""
ServerPage is the "Server" preference sub-page: the Daedalus server's address and token, and a Test button that asks `GET /v1/health`.
"""
try:
    from PySide2 import QtCore, QtWidgets
except ImportError:
    from PySide import QtCore, QtGui as QtWidgets


class _Health(QtCore.QObject):
    result = QtCore.Signal(bool, str)

    def __init__(self, address, token):
        super(_Health, self).__init__()
        self._address = address
        self._token = token

    def run(self):
        import sdk

        try:
            self.result.emit(True, sdk.test_server(self._address, self._token))
        except Exception as error:
            self.result.emit(False, str(error))


class ServerPage(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super(ServerPage, self).__init__(parent)
        self.setObjectName("DaedalusServerPage")
        self.setWindowTitle("Server")
        self._thread = None
        self._worker = None
        self.address_edit = QtWidgets.QLineEdit()
        self.address_edit.setPlaceholderText("http://host:8000")
        self.token_edit = QtWidgets.QLineEdit()
        self.token_edit.setEchoMode(QtWidgets.QLineEdit.Password)
        self.test_btn = QtWidgets.QPushButton("Test")
        self.test_btn.clicked.connect(self._run_test)
        self.status_lbl = QtWidgets.QLabel("")
        form = QtWidgets.QFormLayout(self)
        form.addRow("Address", self.address_edit)
        form.addRow("Token", self.token_edit)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.test_btn)
        row.addWidget(self.status_lbl, 1)
        form.addRow(row)

    def getWidget(self):
        return self

    def loadSettings(self):
        import sdk

        address, token = sdk.get_server()
        self.address_edit.setText(address)
        self.token_edit.setText(token)

    def saveSettings(self):
        import sdk

        sdk.set_server(self.address_edit.text(), self.token_edit.text())

    def _run_test(self):
        address = self.address_edit.text().strip()
        if not address:
            self.status_lbl.setText("No address")
            return
        self.status_lbl.setText("Testing…")
        self.test_btn.setEnabled(False)
        self._worker = _Health(address, self.token_edit.text().strip())
        self._thread = QtCore.QThread()
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.result.connect(self._on_result)
        self._worker.result.connect(self._thread.quit)
        self._thread.start()

    def _on_result(self, ok, message):
        self.test_btn.setEnabled(True)
        self.status_lbl.setText(("✓ " if ok else "✗ ") + message)
