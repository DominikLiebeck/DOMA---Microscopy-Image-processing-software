# Third-party software in DOMA

DOMA itself is licensed under the GNU General Public License v3 or later (`LICENSE`).
The installed program (built with PyInstaller) contains the following open-source components.
Each remains under its own licence; the full licence texts are part of each package
(`*.dist-info` / `licenses` folders in the installed program's `_internal` folder) and are
available from the project pages.

| Component | Licence | Project |
|---|---|---|
| Python | PSF License | https://www.python.org |
| Qt for Python (PySide6, shiboken6) and Qt | LGPL-3.0 (see `licenses/LGPL-3.0.txt`) | https://www.qt.io/qt-for-python |
| NumPy | BSD-3-Clause | https://numpy.org |
| SciPy | BSD-3-Clause | https://scipy.org |
| matplotlib | Matplotlib License (PSF-based) | https://matplotlib.org |
| pandas | BSD-3-Clause | https://pandas.pydata.org |
| pyqtgraph | MIT | https://www.pyqtgraph.org |
| PyOpenGL | BSD | https://pyopengl.sourceforge.net |
| nd2 | BSD-3-Clause | https://github.com/tlambert03/nd2 |
| readlif | GPL-3.0 | https://github.com/nimne/readlif |
| czifile | BSD-3-Clause | https://github.com/cgohlke/czifile |
| tifffile | BSD-3-Clause | https://github.com/cgohlke/tifffile |
| imagecodecs | BSD-3-Clause (bundled codecs: their own permissive licences) | https://github.com/cgohlke/imagecodecs |
| dask, toolz, partd, cloudpickle, fsspec, locket | BSD | https://www.dask.org |
| resource-backed-dask-array | BSD-3-Clause | https://github.com/tlambert03/resource-backed-dask-array |
| ome-types, xsdata, pydantic | MIT | https://github.com/tlambert03/ome-types |
| openpyxl, et_xmlfile | MIT | https://openpyxl.readthedocs.io |
| xlrd | BSD | https://github.com/python-excel/xlrd |
| python-pptx | MIT | https://github.com/scanny/python-pptx |
| imageio-ffmpeg | BSD-2-Clause | https://github.com/imageio/imageio-ffmpeg |
| FFmpeg (bundled by imageio-ffmpeg, with x264; clips as MP4) | GPL-2.0-or-later | https://ffmpeg.org (source: https://ffmpeg.org/download.html) |
| lxml | BSD-3-Clause | https://lxml.de |
| XlsxWriter (python-pptx dependency) | BSD-2-Clause | https://github.com/jmcnamara/XlsxWriter |
| Pillow | MIT-CMU | https://python-pillow.org |
| contourpy, kiwisolver, cycler, fonttools, pyparsing, python-dateutil, packaging | BSD / MIT / Apache-2.0 | matplotlib dependencies |
| certifi | MPL-2.0 | https://github.com/certifi/python-certifi |
| PyInstaller bootloader | GPL-2.0 with bootloader exception | https://pyinstaller.org |

## Qt / PySide6 (LGPL-3.0)

DOMA uses Qt and Qt for Python unmodified, as separate dynamic libraries. In the installed
program they are ordinary files in the `_internal\PySide6` folder and can be replaced by other
compatible versions. The source code of Qt and Qt for Python is available from
https://download.qt.io/official_releases/ and https://code.qt.io/cgit/pyside/pyside-setup.git.

## Trademarks

Nikon, NIS-Elements, Leica, LAS X, Zeiss, ZEN, IN Cell, Imaris, Fiji/ImageJ and other names are
trademarks of their owners. DOMA is not affiliated with or endorsed by them.
