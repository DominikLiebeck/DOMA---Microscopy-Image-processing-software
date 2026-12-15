"""User guide: chapters about every mode and workflow (Help > User Guide, Ctrl+F1)."""

from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt

CSS = """
<style>
h2 { color: #e8eaee; margin-bottom: 4px; }
h3 { color: #8fb8f0; margin-top: 14px; margin-bottom: 2px; }
p, li { color: #d0d4dc; line-height: 135%; }
kbd { background: #3a3d44; border-radius: 3px; padding: 0 4px; color: white; }
.tip { color: #ffd75e; }
td { padding: 2px 10px 2px 0; color: #d0d4dc; vertical-align: top; }
</style>
"""

CHAPTERS = [
    ("start", "Getting started", None, """
<h2>Getting started</h2>
<p>DOMA works with <b>Nikon ND2, Leica LIF, Zeiss CZI and TIFF</b> (also OME- and ImageJ
hyperstacks, time-lapses). Nothing is ever changed in your image files.</p>
<h3>1 · Open your images</h3>
<p><b>File › Open Folder</b> (<kbd>Ctrl+Shift+O</kbd>) or drag folders into the window. The
<b>Explorer</b> (left) lists folders, files and every series / position. Several folders can be
open together; every sub-folder is a <b>sample</b> by default.</p>
<p><b>⚠ next to a file:</b> the file is incomplete – e.g. an ND2 acquisition that was aborted or
a NIS-Elements crash, so the file was never closed properly. DOMA still opens the images that were
written; the tooltip says which ones (e.g. <i>time point 1 of 25, positions 1–4 of 10</i>).</p>
<h3>2 · Choose a mode</h3>
<table>
<tr><td><b>Figure</b></td><td>figure panels: Z plane or projection, square crops in µm, contrast,
merges, scale bars, sections – PDF export.</td></tr>
<tr><td><b>Classify</b></td><td>label every image with one key (e.g. positive / negative), several
categories possible; counts and % per sample.</td></tr>
<tr><td><b>Analyze</b></td><td>colocalization, contact sites, objects, intensities, rim
enrichment, line profiles and <b>counting over time</b>.</td></tr>
<tr><td><b>Plates</b></td><td>plate plans (samples, conditions, stainings of the wells), the
virtual <b>slide storage</b> (also <i>Slides</i> in the toolbar) and the <b>staining
library</b>.</td></tr>
</table>
<p class="tip">Rest the mouse on any control to see what it does (<i>Help › Explanations on
Hover</i> switches this off).</p>
<p>The mode buttons are at the top left (<kbd>Ctrl+Shift+F / K / A / W</kbd>).
The <i>PLATO</i> button analyses IN Cell plate exports (part of DOMA, a page of this window). Time-lapse files: the <b>T</b> slider under Z (Shift + mouse wheel) shows the time points in every mode.</p>
<h3>3 · Projects save themselves</h3>
<p>Every project gets a name when it is created and lives in the <b>DOMA folder</b> (by default
<i>OneDrive\\DOMA</i>, next to the slide storage; <i>File › DOMA Folder</i> changes it):</p>
<table>
<tr><td><i>Projects\\&lt;name&gt;.doma</i></td><td>every project in one place (double-click opens
it)</td></tr>
<tr><td><i>Output\\&lt;name&gt;\\Figures</i></td><td>PDFs, PowerPoint, layouts and the raw TIFF
crops &ndash; one sub folder per section</td></tr>
<tr><td><i>Output\\&lt;name&gt;\\Classify</i></td><td>classification CSV files and reports</td></tr>
<tr><td><i>Output\\&lt;name&gt;\\Analysis</i></td><td>measurements, batch results, counting</td></tr>
<tr><td><i>Output\\&lt;name&gt;\\Exports</i></td><td>TIFF exports, clips, 3D snapshots</td></tr>
</table>
<p>Everything is saved automatically after every change; <kbd>Ctrl+Shift+S</kbd> stores an extra
version. Projects of older versions (in <i>Figure_Output</i> next to the images) still open;
<i>File › Move Project into the DOMA Folder</i> moves one. <i>File › Project Library</i>
(<kbd>Ctrl+Alt+O</kbd>) and the start screen list all projects &ndash; also when the drive with
the images is not connected. Such a project opens anyway (figure list, labels,
results, plate plan) and the images follow as soon as the drive is connected; a new drive letter
is recognised by the drive's name.</p>
<h3>Help</h3>
<p><kbd>Ctrl+F</kbd> searches every function and setting (English or German),
<kbd>F1</kbd> lists all keys, <kbd>Shift+F1</kbd> starts the interactive tour of the mode you
are in.</p>
"""),
    ("figure", "Figures", "figure", """
<h2>Figure mode</h2>
<h3>Workflow</h3>
<ol>
<li>Click an image in the Explorer.</li>
<li>Choose the <b>Z plane</b> (mouse wheel, ↑ / ↓) or the <b>maximum projection</b> (<kbd>M</kbd>).</li>
<li>Click into the image to set the square <b>crop</b>; drag it, <kbd>+</kbd> / <kbd>−</kbd> change
its size (in µm, right panel).</li>
<li>Adjust colours and contrast per channel (right; <kbd>A</kbd> = auto contrast; untick <i>Auto</i> in a channel row to exclude that channel &ndash; its range then stays as you set it, in all modes), choose which
channels go into the merge, the scale bar and the channel names.</li>
<li><b>Annotate</b> (row above the preview): arrows, arrowheads, lines, boxes, ellipses and
text. Pick a tool and draw on a panel of the preview; <kbd>Esc</kbd> stops. Click an annotation to
select it, drag to move, <kbd>Del</kbd> deletes, right-click changes colour, size and where it is
shown. Annotations belong to the image and appear in every panel of it, in the PDF and on the
clipboard.</li>
<li><b>Zoom panel</b>: the magnifier in the <i>Annotate</i> row &ndash; drag a square on the
preview. The region appears enlarged as an extra panel after the merge and is framed in the
merge; drag the frame to move it, size and colour under <i>Zoom</i> on the right.</li>
<li><b>Z order:</b> plane 1 is at the glass, the cells above it. DOMA reads from the file whether a stack was recorded from the top down and then shows it reversed (the status bar says so). <i>Image › Z Order</i> changes it per file or for an upright microscope.</li>
<li>The <b>channel colours</b> come from the file: the channel name (GFP → green, mCherry → red,
DAPI → blue, Cy5 / AF647 → magenta, 488 / 561 / 640 …), else the colour stored in the file
(NIS-Elements, ZEN, LAS X, ImageJ) or the wavelength. A colour you choose yourself stays – also
for new images and in Classify. <i>Image › Channel Colours from the File</i> takes the file's
colours again. The tooltip of the colour box says where a colour came from.</li>
<li><kbd>Enter</kbd> adds the image as a row of the figure (<kbd>Shift+Enter</kbd>: add and go to
the next image). <i>Section</i> starts a new heading (e.g. one per condition).</li>
<li><kbd>Ctrl+E</kbd> exports the PDF (plus the raw TIFF crops). <kbd>Ctrl+Shift+L</kbd> shows the
pages first.</li>
</ol>
<p class="tip">Tip: <kbd>Q</kbd> copies the image as shown to the clipboard (PowerPoint, Word,
Illustrator). Several figures per project: the ⋯ button next to the figure name.</p>
"""),
    ("classify", "Classify", "classify", """
<h2>Classify mode</h2>
<p>Every image is shown with its channels side by side (automatic layout, e.g. 2 × 2 with the
merge on top). One key gives the image its category and DOMA goes on to the next image.</p>
<table>
<tr><td><kbd>→</kbd> / <kbd>1</kbd></td><td>first category</td></tr>
<tr><td><kbd>←</kbd> / <kbd>2</kbd></td><td>second category; <kbd>3</kbd>–<kbd>9</kbd> more</td></tr>
<tr><td><kbd>X</kbd> · <kbd>U</kbd></td><td>exclude the image · undo</td></tr>
<tr><td><kbd>Enter</kbd> / <kbd>Space</kbd></td><td>next image (with <i>several categories per
image</i>: the keys switch categories on / off, Enter goes on)</td></tr>
<tr><td><kbd>M</kbd> · <kbd>I</kbd> · <kbd>H</kbd></td><td>projection · display (colour, gray,
inverted) · hide the names (blind)</td></tr>
<tr><td><kbd>C</kbd> · <kbd>Q</kbd></td><td>comment · copy the panels</td></tr>
</table>
<p>The <b>summary</b> (left) shows N and % per sample – or per <i>sample · condition</i> when
conditions are set in <i>Samples & conditions</i>. Everything is saved after every key press as
<i>classification_summary.csv</i> and <i>classification_results.csv</i>; <i>Report</i> makes a
PDF with every image and its label.</p>
<h3>Classify in 3D</h3>
<p><kbd>D</kbd> (or <i>3D view of every stack</i> on the right) shows every Z-stack as a 3D
volume instead of the panels; the category keys work exactly as before. Set contrast, colours,
rendering and the viewing angle on one image &ndash; every following image is shown the same way
(switch off <i>Auto contrast for every image</i> to keep the display range as well).</p>
<table>
<tr><td>Left mouse &middot; right mouse &middot; wheel</td><td>rotate &middot; move &middot; zoom
(double-click: top view)</td></tr>
<tr><td><kbd>M</kbd> &middot; <kbd>&uarr;</kbd> / <kbd>&darr;</kbd></td><td>rendering (MIP,
volume, surface) &middot; tilt</td></tr>
<tr><td><kbd>Q</kbd> &middot; <kbd>D</kbd></td><td>copy the 3D view &middot; back to 2D</td></tr>
</table>
<p>The volume is drawn by the graphics card. The next images are read in the background and put
on the graphics card while you look at the current one, so the next image appears at once.
<i>Quality</i> sets the size of the volume (512 px is enough for most stacks; more needs more
memory and time). <i>Rock gently</i> turns the volume back and forth &ndash; the easiest way to
see what lies in front. The MIP Z range above the view limits the volume in Z as well.
Brightfield channels ('Plane') are not part of the volume.</p>
"""),
    ("analyze", "Analyze", "analyze", """
<h2>Analyze mode</h2>
<p>Three steps, like in Imaris:</p>
<ol>
<li><b>Where to analyze</b> (left) &ndash; one of three:
<b>Whole image</b> (everything), <b>Crop</b> (one square of a fixed size in &micro;m,
<kbd>F</kbd>; thresholds are found inside the square) or <b>ROIs</b> (shapes you draw around
cells / nuclei: <kbd>R</kbd> rectangle, <kbd>E</kbd> ellipse, <kbd>G</kbd> polygon; one
result per ROI). A number per image &rarr; whole image or crop; a number per cell &rarr; ROIs.
What is not analyzed is shaded; <i>Which one?</i> shows a comparison.</li>
<li><b>Analysis</b> (right): click a tile and follow its numbered steps; the image shows the
result live.</li>
<li><b>Results</b>: <i>Add to results</i> (this image) or <i>All images…</i> (the whole project,
CSV files per image and per sample in <i>Output\\&lt;project&gt;\\Analysis</i>).</li>
</ol>
<table>
<tr><td><b>Contact sites</b></td><td>overlap of two channels (Fiji contact-site macros, 2D / 3D)</td></tr>
<tr><td><b>Colocalization</b></td><td>Pearson, Spearman, Manders M1 / M2 (Costes), scatter plot</td></tr>
<tr><td><b>Intensity</b></td><td>area, mean, integrated density per channel and region</td></tr>
<tr><td><b>Rim enrichment</b></td><td>signal at the border of every object vs. a ring outside</td></tr>
<tr><td><b>Objects</b></td><td>2D or – with <i>Whole Z-stack (3D)</i> above the image – 3D.
Per object: area / volume, shape (2D: perimeter, circularity, ellipse, Feret, solidity; 3D:
surface, sphericity, ellipsoid, Feret, inscribed sphere), intensities of all channels, position,
nearest neighbour. Options: min / max size, exclude objects on the edges, split touching
objects. The numbers are the same as in Fiji (Analyze Particles, 3D Objects Counter,
MorphoLibJ). <i>Label TIFF</i> saves the objects map.</td></tr>
<tr><td><b>Line profile</b></td><td>intensities along a line – a new line replaces the old one,
<kbd>Delete</kbd> or <i>✕ Remove line</i> removes it; lines are shown only in this analysis</td></tr>
<tr><td><b>Counting over time</b></td><td>objects per well and time point → survival (next chapter)</td></tr>
</table>
<p>The image source (current plane, projections, whole Z-stack) is chosen above the image.
<i>Tables</i> (toolbar) shows every result; its <i>Graph</i> button plots a column per sample
(and condition).</p>
"""),
    ("counting", "Counting over time", "analyze", """
<h2>Counting over time (e.g. cell survival)</h2>
<p><i>Analyze › Counting over time</i> counts the objects of one channel in every <b>well</b> at
every <b>time point</b> and calculates the survival per well and the mean ± SD per sample and
condition.</p>
<h3>How DOMA knows the wells and time points</h3>
<ul>
<li><b>Well</b> = one series / position of a file. Its name (A01, B3 …) is read from the position
names of plate acquisitions, or set in <i>Samples & conditions</i> (also from a plate plan).</li>
<li><b>Time-lapse files</b> (T axis): every time point of the file; the time in hours comes from
the file (interval) where it is stored.</li>
<li><b>One file per time point</b>: the time is read from the file name or folder name –
<i>24h</i>, <i>48hpi</i>, <i>2.5 h</i>, <i>30min</i>, <i>d3</i> / <i>day 3</i> – and files whose
names differ only in the time belong to the same plate (e.g. <i>Plate1_24h.nd2</i> and
<i>Plate1_48h.nd2</i>). Times can also be typed into <i>Samples & conditions</i>.</li>
</ul>
<p>Step 4 of the page (<i>Check</i>) shows how DOMA grouped your images, e.g. <i>24 wells on 1
plate × 4 time points (0, 24, 48, 72 h)</i>.</p>
<h3>Samples (step 3) – what the graphs show</h3>
<p>Step 3 lists every well with its <b>sample</b> and <b>condition</b>; the curves and bars are
named and coloured after them (sample colours of the plate plan). Type into a cell – with several
rows selected all of them get the name – or paste a column from Excel (<kbd>Ctrl+V</kbd>).
<i>From plate plan…</i> takes them from a plate of the plate plan (wells by name or
in the order of the series); <i>Wells from names</i> reads A01, B3 … from the position or file
names.</p>
<h3>Detection</h3>
<ul>
<li>Channel, threshold (Otsu / Triangle / Li / Mean / percentile / manual), smoothing,
<b>background</b> removal (like a rolling ball, radius larger than the objects) and the
<b>size</b> range in µm² (removes debris and clumps).</li>
<li><b>Split touching objects</b> separates round objects that touch.</li>
<li>Optional <b>dead stain</b>: an object whose mean intensity in a second channel is above its
threshold counts as dead (red) – the survival then uses only the living ones.</li>
<li>Time-lapse files: <i>Preview time point</i> shows the detection at any time point. Check a
few images of the first and the last time point before counting everything.</li>
</ul>
<h3>Results</h3>
<p><b>Survival</b> = living objects in the well ÷ living objects in the same well at its first time
point × 100 %. The window shows the time course per sample · condition (mean ± SD or SEM, the
single wells optionally), a bar chart at one time point, a plate heat map and the tables.
<i>Counting_per_well_….csv</i> and <i>Counting_per_sample_….csv</i> are saved in
<i>Output\\&lt;project&gt;\\Analysis</i>.</p>
<h3>Quality control</h3>
<p>Every counted image is kept as a small picture with a circle around each counted object
(green alive, red dead). <i>QC: check the images</i> in the results window browses them (filter
by sample, or only images with 0 objects); <i>Open in Analyze</i> shows the full image with the
settings. <i>QC report (PDF)</i> has all pictures on A4 pages
(<i>Counting_QC_….pdf</i>).</p>
<p class="tip">Tip: use the same settings for all plates of an experiment; the settings are
listed at the bottom of the results window (for the methods section).</p>
"""),
    ("samples", "Samples & conditions", None, """
<h2>Samples & conditions</h2>
<p><i>Classify / Analyze menu › Samples & conditions…</i> or right-click images in the Explorer.
One row per image (series): <b>sample</b>, <b>condition</b>, <b>well</b>, <b>time</b>.
Tables, summaries and graphs then show these names instead of file and series – e.g.
<i>WT · DMSO</i> and <i>KO · Drug 10 µM</i>.</p>
<h3>Fast</h3>
<ul>
<li>Select several cells and type: the value goes into all of them.</li>
<li><kbd>Ctrl+V</kbd> pastes a column from Excel, <kbd>Delete</kbd> empties cells.</li>
<li><i>Wells from position names</i> and <i>Times from file names</i> fill these columns
automatically.</li>
<li><i>Link to plate plan…</i> takes sample and condition from a plate of the plate plan – by
the well names, or in order (series 1, 2, 3 … → the planned wells row by row, column by column
or serpentine). Changes in the plan are then used automatically.</li>
</ul>
<p>Grey entries are automatic (folder name, plate plan) – typing replaces them.</p>
"""),
    ("plan", "Plates", "plan", """
<h2>Plates – plate plans</h2>
<p>Plan an experiment on 6-, 12-, 24-, 48-, 96- or 384-well plates. Every well has three layers:
the <b>sample</b> (what is in the well, e.g. the cell line or strain), the <b>condition</b>
(what is done to it, e.g. the drug and its concentration) and the <b>staining</b> of the
coverslip. On the plate the sample fills the well, the condition is the coloured ring and the
staining a small square.</p>
<p><i>Plates</i> in the toolbar (<kbd>Ctrl+Shift+W</kbd>) › <b>Plate plan</b>: the sections
<b>Plates</b> (<kbd>Alt+1</kbd>) and <b>Staining</b> (<kbd>Alt+2</kbd>: antibodies and dyes of
the stainings used on the plates; <i>From library</i> takes them from the staining
library).</p>
<h3>Selecting wells</h3>
<p>Drag over wells · click a row letter or column number (drag across several) · <kbd>Ctrl</kbd>
adds · <kbd>Shift</kbd> extends · arrows (with <kbd>Shift</kbd>: extend) · <kbd>Ctrl+A</kbd>
· click a number in the replicate table to select those wells.</p>
<h3>Assigning</h3>
<ul>
<li>Just start typing on the plate: the name field opens – <kbd>Enter</kbd> assigns.</li>
<li>Click an entry in the list (or press <kbd>1</kbd>–<kbd>9</kbd>) to give it to the selected
wells; without a selection the click selects its wells.</li>
<li><kbd>Tab</kbd> switches samples → conditions → stainings, <kbd>Delete</kbd> removes,
<kbd>X</kbd> excludes a well, <kbd>Ctrl+Z</kbd> / <kbd>Ctrl+Y</kbd> undo / redo,
<kbd>Ctrl+C</kbd> / <kbd>Ctrl+V</kbd> copy a block to another place.</li>
</ul>
<h3>Efficient layouts</h3>
<ul>
<li><b>Quick fill</b>: paste the names (one per line) and fill the selection with one name per
row, per column or with <i>n</i> replicates side by side / one below the other.</li>
<li><b>Dilution series</b> (conditions): compound, start concentration, dilution step, direction
– every column (or row) of the selection gets the next concentration, optionally ending with a
0 control.</li>
<li>Example – same treatment for different cells in neighbouring wells: select columns 1–3,
<i>Quick fill</i> with the three cell lines “one name per column”; then select rows A–D and
assign the condition “Drug” to all of them at once.</li>
<li><i>Duplicate</i> copies a plate (next replicate); right-click an entry for its colour.</li>
</ul>
<h3>Output</h3>
<p><i>File / Export</i>: PDF (one page per plate with legend + a replicate list), CSV, a picture
for PowerPoint, templates to reuse a layout. <i>Link images…</i> connects the plan to the
images later. The plan is saved with the project and also when no images are open.</p>
"""),
    ("plato", "PLATO (IN Cell plates)", None, """
<h2>PLATO – IN Cell plate analysis</h2>
<p>The mode button <i>PLATO</i> (<kbd>Ctrl+Alt+P</kbd>, also <i>Tools › PLATO</i>) shows PLATO as a page of the DOMA window – the analysis of IN Cell
Developer object exports (e.g. object size per field and well) – as part of DOMA, inside this
window. Your PLATO projects, settings and recent files are the same as before.</p>
<h3>Linked with the plate plan</h3>
<p><i>Plate Plan › Samples from Plate Plan…</i> (PLATO menu): the wells of a plate of the plate
plan name the PLATO samples (sample · condition, sample or condition, with the plate plan
colours); wells excluded there are excluded in PLATO.</p>
"""),
    ("slides", "Slide storage", "plan", """
<h2>Slide storage</h2>
<p>A virtual copy of your slide boxes – one file in your private OneDrive
(<i>DOMA/DOMA_lab_storage.json</i>), the same for all experiments and computers (⋯ ›
<i>Storage file…</i> shows or changes it; a backup is kept every day).</p>
<h3>New coverslips</h3>
<p><b>+ Coverslips…</b> (left, below <i>To mount</i>): experiment (optional, groups them),
<b>sample</b>, <b>condition</b> and the <b>staining</b> with its parameters – type, target,
reagent / antibody, host, dilution, fluorophore, lot. Pick a staining from the <b>staining
library</b> (<i>Plates › Staining library</i>) or type a new one and tick <i>Save to the
staining library</i>. <i>Number</i> makes several at once (labels /1, /2 …). Double-click a
coverslip (or <i>Edit…</i>, right-click on a slide) to change it later.</p>
<h3>From wells to slides</h3>
<ol>
<li><b>Plate plan</b> (optional): select the wells the coverslips come from → <i>Coverslips from wells</i>.
Every coverslip keeps the sample, condition and staining of its well – also when you change
the plate later. A small circle on the well shows that it was taken (filled: mounted).</li>
<li><b>Slides</b>: the coverslips wait in <i>To mount</i>. Drag them onto a slide, or onto an
empty slot (a new slide), or click <i>Mount…</i>: <i>n</i> coverslips per slide, optionally a
new slide for every sample / condition / staining, into the next free slots of a box.</li>
<li>Slides get labels like <i>DL261111-1</i> (initials of the author + date + number; ⋯ ›
<i>Slide label prefix…</i>).</li>
</ol>
<h3>Working with the boxes</h3>
<ul>
<li>Every box is a tab (<i>+ Box</i>; <i>Box…</i>: name, location such as “4 °C fridge 2”,
number of slots, colour). <i>Bench</i> holds slides that are not stored yet.</li>
<li>Drag a slide to another slot (an occupied slot swaps) or onto a box tab; drag a coverslip
to another place or back to <i>To mount</i>.</li>
<li>A slide shows its label, the experiment and the medium; the coverslips are filled with the
colour of the sample (or condition / staining / experiment – <i>Colour</i>), ringed with the
condition and carry small dots for the channels of the staining.</li>
<li><b>Find</b> searches all boxes for samples, conditions, antibodies, labels or experiments
and marks the slides (<kbd>Enter</kbd> jumps to the next one).</li>
<li>Click a slide for its details (label, date, medium, places, notes, the coverslips);
double-click an empty slot for a new slide; <kbd>Delete</kbd> deletes a slide (its coverslips
go back to <i>To mount</i>), <kbd>Ctrl+Z</kbd> undoes.</li>
</ul>
"""),
    ("graphs", "Tables & graphs", None, """
<h2>Tables & graphs</h2>
<p><i>Tables</i> (toolbar, <kbd>Ctrl+Shift+D</kbd>) lists the results of this session and every
CSV file of the project: sort by clicking a column, filter, select cells for mean / SD / SEM,
<kbd>Ctrl+C</kbd> for Excel or Prism.</p>
<p><b>Graph</b> plots one column grouped by sample (and condition): dots with mean ± SD / SEM,
bars or boxes – copy it or save it as PNG, PDF or SVG.</p>
"""),
    ("keys", "Keyboard", None, """
<h2>Most used keys</h2>
<table>
<tr><td><kbd>Ctrl+F</kbd></td><td>search every function</td></tr>
<tr><td><kbd>F1</kbd> / <kbd>Shift+F1</kbd> / <kbd>Ctrl+F1</kbd></td><td>all keys / tour / this guide</td></tr>
<tr><td><kbd>Ctrl+Shift+F / K / A / W</kbd></td><td>Figure / Classify / Analyze / Plates & Slides</td></tr>
<tr><td><kbd>Ctrl+Alt+I</kbd> · <kbd>Ctrl+Alt+L</kbd> · <kbd>Ctrl+Alt+V</kbd></td><td>image information & metadata · layout editor · make a clip (MP4 / GIF)</td></tr>
<tr><td><kbd>Delete</kbd> · <kbd>Esc</kbd></td><td>Analyze: remove the selected (or last) ROI / line · stop drawing</td></tr>
<tr><td><kbd>A</kbd> · <kbd>M</kbd> · <kbd>Q</kbd></td><td>auto contrast · projection · copy</td></tr>
<tr><td><kbd>Ctrl+S</kbd> · <kbd>Ctrl+E</kbd></td><td>save · export the PDF</td></tr>
</table>
"""),
]


class GuideWindow(QtWidgets.QDialog):
    def __init__(self, win):
        super().__init__(win, Qt.Window)
        self.win = win
        self.setWindowTitle("DOMA – user guide")
        self.resize(980, 700)
        h = QtWidgets.QHBoxLayout(self)
        left = QtWidgets.QVBoxLayout()
        self.lst = QtWidgets.QListWidget()
        self.lst.setFixedWidth(210)
        for key, title, _, _ in CHAPTERS:
            it = QtWidgets.QListWidgetItem(title)
            it.setData(Qt.UserRole, key)
            self.lst.addItem(it)
        self.lst.currentRowChanged.connect(self.show_chapter)
        left.addWidget(self.lst, 1)
        self.b_tour = QtWidgets.QPushButton("Show me (tour)")
        self.b_tour.setObjectName("btn_pdf_side")
        self.b_tour.clicked.connect(self._tour)
        left.addWidget(self.b_tour)
        h.addLayout(left)
        self.text = QtWidgets.QTextBrowser()
        self.text.setOpenExternalLinks(True)
        h.addWidget(self.text, 1)
        self.lst.setCurrentRow(0)

    def show_chapter(self, i):
        if 0 <= i < len(CHAPTERS):
            key, title, mode, html = CHAPTERS[i]
            self.text.setHtml(CSS + html)
            self.b_tour.setVisible(mode is not None)
            self.b_tour.setText(f"Show me in DOMA ({title})")

    def select(self, key):
        for i, c in enumerate(CHAPTERS):
            if c[0] == key:
                self.lst.setCurrentRow(i)
                return True
        return False

    def _tour(self):
        mode = CHAPTERS[self.lst.currentRow()][2]
        if mode:
            self.win.start_tour(mode)
            self.win.raise_()
            self.win.activateWindow()


def show_guide(win, chapter=None):
    g = getattr(win, "_guide", None)
    if g is None:
        g = GuideWindow(win)
        win._guide = g
    if chapter:
        g.select(chapter)
    g.show()
    g.raise_()
    g.activateWindow()
    QtCore.QTimer.singleShot(0, g.raise_)
    return g
