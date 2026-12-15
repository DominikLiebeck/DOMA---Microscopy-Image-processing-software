"""Disclaimer / terms of use, shown in Help › About and once at the first start."""

from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt

TERMS_VERSION = "1"

DISCLAIMER_HTML = """
<h3>Terms of use and disclaimer</h3>
<p><b>1. Research software, provided "as is".</b> DOMA (including the PLATO plate analysis)
is made available free of charge, as is and as available, without any warranty of any kind,
express or implied &ndash; in particular without warranty that results are correct, complete
or suitable for a particular purpose, and without warranty that the software works without
errors or interruptions.</p>
<p><b>2. Not a medical device.</b> DOMA is a tool for basic research. It is not a medical
device and must not be used for diagnosis, therapy or any other clinical decision.</p>
<p><b>3. Your responsibility for results.</b> Image analyses depend on the data, the settings
chosen and the methods implemented. The user alone is responsible for choosing suitable
settings, for checking and validating every result (e.g. visually and against established
tools) before relying on it, and for all conclusions, publications, theses, reports and
decisions based on it. Statistics are aids and do not replace an appropriate experimental
design or statistical advice.</p>
<p><b>4. Limitation of liability.</b> To the fullest extent permitted by applicable law, the
author and contributors are not liable for any damage or loss arising from the use of, or the
inability to use, DOMA &ndash; including incorrect, incomplete or misinterpreted results, loss
or corruption of data, lost time or material, and consequences for experiments, publications,
theses or funding. This limitation does not apply to liability for intent or gross negligence,
for injury to life, body or health, or where liability cannot be excluded by mandatory law
(e.g. product liability law).</p>
<p><b>5. No support obligation.</b> There is no claim to support, maintenance, updates or bug
fixes. Keep backups of your raw data; DOMA never changes raw image files, but projects,
exports and lab book entries are your own responsibility.</p>
<p><b>6. Data.</b> DOMA works locally. Images, results and lab book data leave the computer
only when you yourself send them (e.g. to eLabFTW). To look for a newer version DOMA asks
GitHub (github.com, GitHub Inc.) for the latest published release; only this request &ndash;
your IP address and DOMA's version &ndash; reaches GitHub. Switch it off in Help &rsaquo; Look
for Updates at Start.</p>
<p><b>7. Licence, third-party software and trademarks.</b> DOMA is free software under the
GNU General Public License, version 3 or later (file LICENSE); the warranty and liability
clauses of that licence (sections 15&ndash;17) apply in addition to these terms. DOMA uses
open-source components under their own licences (file THIRD_PARTY_LICENSES.md; among others
Qt for Python / PySide6 &ndash; LGPLv3, readlif &ndash; GPLv3, NumPy, SciPy, matplotlib,
pyqtgraph, pandas, tifffile, imagecodecs, nd2, czifile, dask).
Nikon, NIS-Elements, Leica, LAS X, Zeiss, ZEN, IN Cell, Imaris, Fiji/ImageJ and other names
are trademarks of their owners; DOMA is not affiliated with or endorsed by them.</p>
<p><b>8.</b> Using DOMA means accepting these terms. If you do not accept them, do not use
DOMA.</p>
<hr>
<h3>Haftungsausschluss (Kurzfassung)</h3>
<p>DOMA (einschließlich PLATO) wird kostenlos und ohne jede Gewähr bereitgestellt
(&bdquo;wie besehen&ldquo;), insbesondere ohne Gewähr für Richtigkeit, Vollständigkeit oder
Eignung der Ergebnisse. DOMA ist Forschungssoftware und kein Medizinprodukt. Die Nutzerin bzw.
der Nutzer ist allein dafür verantwortlich, geeignete Einstellungen zu wählen, alle Ergebnisse
vor ihrer Verwendung zu prüfen und zu validieren und für alle daraus gezogenen Schlüsse,
Veröffentlichungen und Entscheidungen. Eine Haftung des Autors für Schäden jeglicher Art
&ndash; z. B. durch fehlerhafte Analysen, Datenverlust oder Folgen für Experimente,
Veröffentlichungen oder Abschlussarbeiten &ndash; ist ausgeschlossen, soweit gesetzlich
zulässig. Unberührt bleibt die Haftung für Vorsatz und grobe Fahrlässigkeit, für Schäden aus
der Verletzung von Leben, Körper oder Gesundheit sowie nach zwingenden gesetzlichen
Vorschriften (z. B. Produkthaftungsgesetz). Ein Anspruch auf Support oder Updates besteht
nicht. Für die Suche nach neuen Versionen fragt DOMA bei GitHub an; dabei wird nur diese
Anfrage (IP-Adresse, DOMA-Version) übertragen &ndash; abschaltbar unter Help &rsaquo; Look for
Updates at Start.</p>
"""


def _dialog(parent, title, intro, accept_text=None, quit_text=None):
    dlg = QtWidgets.QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.resize(720, 640)
    v = QtWidgets.QVBoxLayout(dlg)
    if intro:
        lab = QtWidgets.QLabel(intro)
        lab.setWordWrap(True)
        lab.setTextFormat(Qt.RichText)
        lab.setOpenExternalLinks(True)
        v.addWidget(lab)
    tb = QtWidgets.QTextBrowser()
    tb.setOpenExternalLinks(True)
    tb.setHtml(DISCLAIMER_HTML)
    v.addWidget(tb, 1)
    bb = QtWidgets.QDialogButtonBox()
    if accept_text:
        ok = bb.addButton(accept_text, QtWidgets.QDialogButtonBox.AcceptRole)
        ok.setDefault(True)
    if quit_text:
        bb.addButton(quit_text, QtWidgets.QDialogButtonBox.RejectRole)
    if not accept_text and not quit_text:
        bb.addButton(QtWidgets.QDialogButtonBox.Close)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    v.addWidget(bb)
    dlg.text = tb
    return dlg


def show_about(parent, header_html):
    dlg = _dialog(parent, "About", header_html)
    if getattr(parent, "_testing", False):
        dlg.show()
        return dlg
    dlg.exec()
    return dlg


def first_start(parent, settings):
    """Once (per version of the terms): the user confirms the terms. False = quit."""
    if str(settings.value("terms_accepted", "")) == TERMS_VERSION:
        return True
    dlg = _dialog(parent, "DOMA – terms of use",
                  "<b>Welcome to DOMA.</b> Please read the terms of use once. DOMA is free "
                  "research software; you check and validate every result yourself.",
                  accept_text="I understand and accept", quit_text="Quit")
    if dlg.exec() == QtWidgets.QDialog.Accepted:
        settings.setValue("terms_accepted", TERMS_VERSION)
        return True
    return False


def short_notice():
    return ("Research software without warranty – check and validate every result "
            "yourself (Help › About).")


__all__ = ["DISCLAIMER_HTML", "show_about", "first_start", "short_notice", "QtCore"]
