# DOMA – Dominik's Microscopy Image Analyzer

Microscopy workbench for **Nikon ND2, Leica LIF, Zeiss CZI and (OME-/ImageJ-) TIFF** files with
four modes, a 3D viewer and a TIFF exporter. An **interactive tour** (Shift+F1) and the
**user guide** (Ctrl+F1) explain every part:

* **Figure** – pick Z planes or maximum projections, set square crops in µm, adjust contrast and
  channel colors, build merges, add scale bars, group rows into sections per condition, and
  export a lossless PDF together with the raw TIFF crops.
* **Classify** – choose which channels are shown (each as its own image, own colour,
  brightfield as the current plane) plus a merge, arranged automatically (e.g. 2 × 2 with the
  merge centred on top), then label every image (or series) with one key press (e.g. *Positive* / *Negative*,
  up to 9 categories), across many folders and files. Optionally *several categories per
  image* (the keys switch categories on / off, Enter or Space goes to the next image).
  Results per sample (N, counts, %) are
  written to `classification_summary.csv` / `classification_results.csv` after every label.
* **Analyze** – masks (Otsu / Triangle / Li / percentile / manual threshold, smoothing,
  minimum size), ROIs (rectangle, ellipse, polygon, background ROI), colocalization (Pearson,
  Spearman, Manders M1/M2 with Costes or manual thresholds, overlap coefficient, scatter
  plot), intensity measurements (area, mean, integrated density, min/max, background
  subtraction), object counting, rim enrichment (signal at the border of every mask object,
  e.g. a protein at a membrane, relative to a reference ring
  outside), line profiles – on single planes, projections or whole
  Z-stacks (3D). *Batch analysis* runs everything on all images and writes CSV files per
  image and per sample (mean, SD, SEM, N) to `Analysis` in the output folder.
  **Counting over time**: objects (e.g. cells) per well and time point – time-lapse files
  (T axis) or one file per time point (`24h`, `48h`, `d3` in the name) – optionally with a
  dead stain; samples assigned to the wells beforehand (also from the plate plan), survival
  per well and mean ± SD per sample · condition, time-course graphs, bar charts, a plate heat
  map and a **QC report** (every image with its counted objects).
* **Plates & Slides** (toolbar *Plates*) – **plate plans** (6 to 384 wells, three layers:
  samples, conditions, stainings; drag-select, type + Enter, quick fill, dilution series, copy /
  paste, undo; PDF / CSV / picture) that name the images, PLATO and the counting, the virtual
  **slide storage** (coverslips → slides → boxes, searchable; new coverslips with sample,
  condition and staining with all parameters, or from wells of the plate plan) and the
  **staining library** (antibodies and dyes with host, dilution, fluorophore, lot). The lab book
  of earlier versions was removed in 3.23 (its files are left untouched).
* **Image information & metadata** (*Image › Image Information & Metadata…*, **Ctrl+Alt+I**) –
  microscope type from the file (confocal, spinning disk, widefield …, also in the header
  above the image), objective, detector, calibration, channels, and *all* metadata of the file
  as a searchable tree (export as JSON / text).
* **PLATO** (mode button *PLATO*, **Ctrl+Alt+P**) – the IN Cell Developer plate analysis is part
  of DOMA, a page of the DOMA window (nothing to install separately): samples from the plate
  plan.
* **Section view** (*Image › Section View*, **Ctrl+4**) – like Imaris *Section*: XY with the
  orthogonal XZ and YZ slices through a crosshair, Z stretched to its real µm; click / drag moves
  the crosshair, wheel = Z, Ctrl + wheel = zoom, time points typed or played; *Copy* puts all
  three views on the clipboard.
* **Playback** – ▶ next to the Z and T fields plays through the planes or the time-lapse
  (loops; right-click: 1–15 frames per second), in Figure, Analyze, Classify and the section
  view.
* **Time-lapse files** – the time points are a second axis next to Z in every mode: a **T**
  slider under the Z slider (shown when the file has more than one time point), **Shift +
  mouse wheel**, **Shift + ← / →** or **, / .** – or type the exact plane / time point into the field next to each slider (Enter). The panel caption, the PDF, TIFF export, the 3D
  view and the result tables name the time point (*T 4/6 · 1.5 h*).
* **Samples & conditions** – every series gets a sample, condition, well and time point (by
  hand, from position / file names or from a plate plan); tables, summaries and graphs use
  these names instead of file / series. *Tables › Graph* plots any result column per sample
  (and condition).
* **3D view** (Ctrl+3) – volume rendering with true Z scaling, orthogonal views XY / XZ / YZ,
  crops of the Figure / Analyze mode in 3D, trimming, a cut plane in any orientation with the
  section image, snapshot (PNG) and turntable animation (GIF), saved to `3D` in the output folder.
* **PDF layout preview** (Ctrl+Shift+L) – the pages exactly as they will be exported.
* **Export TIFF** – current plane or crop, or batch export of maximum projections, single planes
  or whole Z-stacks of many images (raw data, calibrated, all channels).

## Install on Windows

DOMA replaces *ND2 Figure Builder 2* (it is removed during installation; recent projects and
settings are taken over). The original *ND2 Figure Builder* is not touched.


1. Double-click **`install_windows.bat`**.
2. Wait until it says *installed* (the first run downloads ~150 MB of packages and takes a few
   minutes; later updates are faster).
3. Start **DOMA** from the Start menu or the desktop icon.

No administrator rights are needed (Mac: see below). The program is installed to
`%LOCALAPPDATA%\Programs\DOMA`. Requirements: Windows 10/11 and an internet connection for the
first installation. **Python does not have to be installed:** the installer uses a Python 3.10 – 3.14
(64-bit) that is already on the computer (also when it is not on PATH), otherwise it asks once and
installs a private Python 3.13 from python.org that only DOMA uses (only for this user, removed again
when DOMA is uninstalled). Python 3.15 or newer is skipped because the required packages do not exist
for it yet.

**Update:** DOMA looks for a newer published version at every start and shows *Update
available* at the bottom right; one click downloads and installs it (*Help › Check for Updates*,
switch off with *Help › Look for Updates at Start*). Alternatively run `install_windows.bat`
again from a new DOMA folder.
**Uninstall:** *Settings → Apps → DOMA – Dominik's Microscopy Image Analyzer → Uninstall*. Projects, PDFs and ND2 files
are never deleted.

After installation, ND2/LIF/CZI/TIFF files also offer *Open with → DOMA* (your
default programs, e.g. NIS-Elements, LAS X or ZEN, are not changed).

## Install on a Mac

1. Copy the whole DOMA folder to the Mac (or let OneDrive sync it; the files must be downloaded,
   not "online only").
2. Double-click **`install_mac.command`**. If macOS refuses to open it, open *Terminal*, type
   `bash ` (with a space), drag `install_mac.command` into the window and press Enter.
3. Wait until it says *installed* (first run: downloads ~200 MB of packages, 3–6 minutes).
4. Start **DOMA** from Launchpad, Spotlight (⌘ Space, “DOMA”) or `~/Applications`
   (drag it to the Dock to keep it there).

No administrator rights are needed. Requirements: macOS 12 or newer (Apple Silicon or Intel).
Python 3.10+ is used for the installation (from python.org or Homebrew); if there is none, the
installer offers to download a private Python that only DOMA uses. The build environment lives in
`~/Library/Application Support/DOMA` (not in OneDrive), the app in `~/Applications/DOMA.app`.

On the Mac, *Ctrl* shortcuts are **⌘** shortcuts (⌘ F search, ⌘ E export, ⌘ + scroll to zoom …).
ND2/LIF/CZI/TIFF files offer *Open With → DOMA*, `.doma` projects open with a double-click, and
files or folders can be dropped onto the DOMA icon in the Dock. The first time DOMA opens a file in
*Documents*, *Desktop* or *OneDrive*, macOS asks for permission – click *Allow*.

**Update:** *Help → Check for Updates* (or run `install_mac.command` again).
**Uninstall:** double-click `uninstall_mac.command`. Projects, PDFs and image files are never deleted.

## Working with the program

| | |
|---|---|
| **Explorer** | *Open Folder* (Ctrl+Shift+O) adds a folder like a project folder in VS Code; several folders and single files are possible; drag & drop works too |
| **Remove files** | select them in the Explorer and press **Del** (or right-click). Nothing is deleted on disk |
| **Incomplete ND2 files** | if an acquisition was aborted or NIS-Elements crashed, the ND2 file is not closed properly (its chunk map is missing) and other programs cannot open it. DOMA opens it anyway with the images that were written and marks it with ⚠ in the Explorer; the tooltip (and the status bar when it is loaded) says how many images of the planned acquisition are in the file, e.g. *4 of 250 images: time point 1 of 25, positions 1–4 of 10*. Positions without images are left out, each position shows its time points up to the last one written. Images that were never written cannot be recovered |
| **Modes** | toolbar *Figure* / *Classify* / *Analyze* / *Plates* (Ctrl+Shift+F / K / A / W); *Slides* opens the slide storage. **Help:** *Interactive Tour* (Shift+F1) walks through the mode you are in, *User Guide* (Ctrl+F1) has a chapter per mode and workflow |
| **Plates & Slides** | *Plates* (toolbar): on the left *Plate plan*, *Slide storage* and *Staining library*. The lab book of DOMA ≤ 3.22 (entries, protocol, notebook, results, eLabFTW) was removed; its files in `DOMA/Labbook` are left untouched, their stainings were added to the staining library once |
| **Plates** | *Plate plan* › section *Plates* (**Alt+1**): plates as tabs (6 – 384 wells, *Duplicate* for replicates). Three layers, **Tab** switches: *Samples* (well filling), *Conditions* (coloured ring) and *Stainings* (small square). Select: drag · row letter / column number (drag across several) · Ctrl adds · Shift extends · arrows (+Shift) · Ctrl+A. Assign: start typing a name + **Enter** · click an entry · keys **1–9**. **Delete** removes, **X** excludes, **Ctrl+C / Ctrl+V** copies a block, **Ctrl+Z / Ctrl+Y**. *Quick fill*: names one per line → one per row / column or *n* replicates; *Dilution series*: start, step, direction, 0 control. The replicate table (sample × condition) selects the wells of a cell. *File / Export*: PDF, CSV, picture, templates (`.domaplate`); the plan is saved with the project and also without images. *Link images…* connects it to the images |
| **Staining** | per staining: type, target, reagent, host, dilution, fluorophore (gives the channel colour), lot. *Staining library* (Plates & Slides) keeps them for coverslips and plate plans; *Plate plan* › *Staining* (**Alt+2**): the stainings of the plan (*From library* / *Save to library*), assigned on the plate (layer *Staining*) |
| **Coverslips → slides** | **+ Coverslips…** (slide storage, left): experiment, sample, condition and the staining with its parameters (from the staining library or typed in, *Save to the staining library*), number and label; double-click / *Edit…* changes coverslips later. Or *Plate plan*: select wells → **Coverslips from wells** (they keep sample, condition and staining of the well and follow later changes of the plan; a small circle marks the well). *Slides*: drag coverslips from *To mount* onto a slide or an empty slot, or **Mount…** (n per slide, new slide per sample / condition / staining, into the next free slots). Boxes are tabs (*+ Box*, *Box…*: location, slots, colour), *Bench* = not stored yet; drag slides between slots or onto a box tab; **Find** searches samples, antibodies, labels in all boxes; Ctrl+Z undoes. Labels like *DL261111-1* (initials + date + number). Saved in one file in your private OneDrive (`DOMA/DOMA_lab_storage.json`, daily backup) – the same for all experiments and computers |
| **PLATO** | mode button *PLATO* (**Ctrl+Alt+P**, also *Tools › PLATO*): the IN Cell plate analysis as a page of the DOMA window (projects and settings as before; its menus are under *PLATO* in the menu bar). Part of DOMA – the installer builds it in, nothing else to install. Its *Plate Plan* menu: *Samples from Plate Plan…* (wells of a plate of the plate plan name the PLATO samples, with its colours; excluded wells too). *③ Output* with *one row per sample and data set*: **Order** *replicate by replicate* (R1 with all samples, then R2 …) and **Replicates** *one table per replicate* (below each other or side by side; Excel: one sheet per replicate); *Replicates* tab: *Replicate by replicate* columns |
| **Samples & conditions** | Classify / Analyze menu or right-click images: one row per series — sample, condition, well, time (h). Select cells and type to fill them all, Ctrl+V pastes a column, *Wells from position names*, *Times from file names*, *Link to plate plan…* (by well names, or in order: rows / columns / serpentine). Results get the columns *sample*, *condition*, *well*; summaries are per *sample · condition* |
| **Counting over time** | Analyze › *Counting over time*: 1. objects (channel, threshold, smoothing, background radius, size range in µm², split touching objects; time-lapse files: *Preview time point*), 2. optional dead stain (objects above its threshold are dead), 3. **samples**: every well with sample and condition — the names (and plate plan colours) of the curves; type into cells (several rows selected: all), paste a column, *From plate plan…*, 4. *Check* shows the wells × time points found, *Count all wells over time* runs everything. Survival = alive objects ÷ alive objects of the same well at its first time point × 100 %. Results window: time course (± SD / SEM, single wells), bars at one time point, plate heat map, tables; **QC: check the images** (every image with a circle around each counted object, green alive / red dead; filter by sample or 0 objects; *Open in Analyze*), *QC report (PDF)*. Files in `Analysis`: `Counting_per_well_*.csv`, `Counting_per_sample_*.csv`, `Counting_QC_*.pdf` and the pictures in `Counting_QC_*` |
| **Objects (2D and 3D)** | Analyze › *Objects*: mask (channel, threshold, blur, fill holes) → objects → results. With **Whole Z-stack (3D)** above the image the objects are found and measured in 3D. Objects are 8-connected (2D) / 26-connected (3D) like Fiji. Options: min / max size, *Exclude objects on the edges*, *Split touching objects* (distance map, true voxel size), *Shape measurements*. **Per object, 2D**: area, intensities per channel (mean, SD, min, max, integrated density), centroid, bounding box, perimeter, circularity, fitted ellipse (major, minor, angle), aspect ratio, roundness, Feret and minimum Feret, solidity, nearest-neighbour distance. **Per object, 3D**: volume (voxels, µm³), surface area (Crofton, 13 directions), sphericity, equivalent ellipsoid radii and elongations, maximum Feret diameter, largest inscribed sphere, equivalent sphere diameter, surface voxels and voxel-face surface, distance of the surface to the centroid, centroid, centre of mass per channel, bounding box, Z planes, touches border, intensities per channel (mean, SD, min, max, median, integrated density), nearest neighbour. **Per image / ROI**: count, total and mean area / volume, area / volume fraction, objects per 1000 µm² / µm³. *Label TIFF* saves the objects map. Batch works in 2D and 3D. **Checked against Fiji** on test images (part of DOMA's tests): 2D identical to *Analyze Particles* (differences < 0.001 %); 3D volume, surface voxels, surface, intensities, centroids identical to the *3D Objects Counter*; surface area, sphericity, ellipsoid and Feret identical to *MorphoLibJ* (within the 3 decimals Fiji prints). Deliberately different: the inscribed sphere uses the exact Euclidean distance with the true voxel size (MorphoLibJ: chamfer approximation that ignores a different Z step) |
| **Line profiles** | Analyze › *Line profile* (**L**): a new line replaces the old one (*Keep several lines* for more); **Delete** or **✕ Remove line** (tab *Line profile*; right-click: all lines) removes it, **Esc** stops drawing. Lines are shown only while the line profile is open and are not copied with *Copy to all* |
| **Stability** | very large images (e.g. 7000 × 7000 px, 3 channels) need a lot of memory: DOMA limits its caches to the memory of the computer, frees them when memory gets low (message at the bottom) and keeps running when one step runs out of memory. If DOMA was closed unexpectedly, the next start says so; *Help › Error Log…* opens the reports (`crash.log`, `errors.log`) |
| **Crop** | click the image; drag the yellow square; `+` / `−` change its size |
| **Z** | mouse wheel, ↑ / ↓, or the slider; **M** = maximum projection |
| **Full resolution** | **1** = 100 %, **Z** = zoom to crop, **H** = whole image |
| **Auto contrast** | **A**. **Exclude channels:** untick *Auto* in a channel row (Figure and Classify; the **A** button next to the histogram in Analyze) and auto contrast never touches that channel again — its range stays as you set it, in all three modes, stored in the project. *View → Auto Contrast Settings…* shows how black and white are set — with the values of the image shown (background level, noise, black and white point per channel, histogram) — and makes everything adjustable. Algorithm: **black = background level + k × noise** (background = most frequent intensity, noise = robust SD of the darker pixels; never below the darkest *x* % and at most 70 % of the range, so dim images keep their signal); **white** = the brightest 0.05 % are saturated. Presets *Off* (classic: darkest 0.1 %), *Low* (k = 0), *Medium* (k = 1, default), *High* (k = 2), *Very high* (k = 3), or any k. Applies to Figure, Classify and Analyze and is remembered; in Analyze the tooltip of every channel histogram shows the numbers (dashed line = background level) |
| **Add a row** | **Enter** (Shift+Enter: add and go to the next image) |
| **Sections** | *Section* button: one heading per condition. Drag a collapsed section to move it with its panels, an expanded heading to split panels. **Ctrl+Z / Ctrl+Y** undo / redo |
| **Save** | **Ctrl+S** save · **Ctrl+Shift+S** save as `.doma` version |
| **Export PDF** | **Ctrl+E** — PDF + raw TIFF crops in the output folder |
| **Clips** | *Image › Make Clip…* (**Ctrl+Alt+V**): a short movie of the current image as shown in the Figure mode (channels, colours, contrast, crop, projection) – through the **time points** or as a **fly-through of the Z stack**. Frames from / to / every n-th, speed (frames per second; the length is shown). Picture: merge, one channel or all panels in a row (with titles), size 1–4× (pixels repeated). **Time stamp** in ms, s, min, h, days, mm:ss, hh:mm:ss or hh:mm with decimals and a prefix (*t = *, *hpi* …), starting at 0 with the first frame or with an offset (e.g. +24 h); times from the file (ND2: the recorded time of every frame, also irregular intervals; ImageJ TIFF: the frame interval) or your own interval. Scale bar, title, corner, text size and colour. Preview with play button. Saved as **MP4** (H.264, plays in PowerPoint), **GIF** (loops), TIFF stack or PNG frames |
| **Image information & metadata** | **Ctrl+Alt+I** (*Image* menu, right-click an image in the Explorer): *Overview* – microscope type read from the file (ND2: the NIS-Elements modality flags, e.g. *Spinning-disk confocal (SoRa)*, *Laser-scanning confocal*, *Widefield fluorescence*, TIRF, SIM, brightfield …; LIF: confocal / camera system; CZI and OME-TIFF: the acquisition mode, Airyscan), objective, NA, immersion, pinhole, zoom, detector / camera, date, pixel size, Z step, channels with excitation / emission; *Copy Overview* for the methods section. *All metadata*: everything the file stores as a searchable tree (ND2: attributes, metadata, text info, experiment loops, frame metadata, events, all NIS-Elements values; Leica / ZEISS XML; TIFF tags, ImageJ, OME-XML) – right-click copies a value or its path, *Export Metadata…* writes JSON or text. The microscope type is also shown in the header above the image (Figure and Analyze; tooltip: objective, NA …) |
| **Export PowerPoint** | *File → Export PowerPoint…* (also on the arrow of *Export PDF* and the *PowerPoint…* button under the PDF settings): the same pages as the PDF as slides. Every panel is its own picture with its original pixels (lossless, enlarged by pixel repeat so PowerPoint shows them sharp); channel titles, captions and section headings are text boxes; scale bars and annotations are PowerPoint shapes grouped with their picture, so they move and scale with it (or, if you choose, burned into the picture). Slide size: as the PDF page, 16:9 or 4:3 (the page content is fitted to the slide), or *one slide per panel*. The speaker notes list file, Z plane / projection, contrast and pixel size of every panel. You choose where the file is saved |
| **Layout Editor** | **Ctrl+Alt+L** (toolbar, *View* menu or the *Layout Editor…* button under the PDF settings): arrange the panels of the current figure freely on a page. It opens with the rows of the PDF and lists every panel (channels, merge, zoom) on the left – drag them onto the page or double-click. Drag to move, the blue corner resizes (aspect ratio kept); panels snap to the grid, the margins, the page centre and the edges of other panels (pink guide lines, **Alt** = no snapping); arrow keys move by 0.5 mm (**Shift**: one grid step). *Align* (left / right / top / bottom / centres, distribute, same size), *Arrange in Grid* (**G**), *Add Text* (**T**, double-click to edit), *Panel Letters* (**L**: bold A, B, C … above the selected panels, or the first panel of every row), several pages, **Ctrl+Z / Ctrl+Y**. Page: A4 / US Letter (portrait, landscape), journal widths (single column 85 mm, 1.5 columns 114 mm, double column 178 mm), slide 16:9 or any size; grid, margin, panel gap, font sizes of titles and scale bars. Per panel: title on / off or own text, scale bar as in the figure / shown / hidden. Panels keep their contrast, crop, annotations and scale bar from the Figure mode – change them there and press **F5** in the editor. *Export*: PDF (lossless pictures, *dpi* setting of the PDF), PowerPoint (editable) or PNG / TIFF. The layout is saved with its figure in the project |
| **Z order** | plane 1 is always at the glass, the cells above it – whatever way the stack was recorded. DOMA reads the direction from the file (NIS-Elements Z-stack direction or the Z positions of the first and last plane, LAS X Z step, OME plane positions) and reverses stacks recorded from the top down; the status bar says so when it happens. *Image › Z Order*: switch the automatic correction off, *Upright Microscope* (the glass is above the cells there), *Reverse Z Order of This File* by hand, *Automatic for This File*; Explorer right-click: *Reverse Z order* for many files. Applies to every mode, the 3D view, TIFF export and deconvolution. Figure rows keep showing the same physical planes when the order changes (also rows of older projects) |
| **Explanations on hover** | rest the mouse on any button, field or menu entry: below its short tip an explanation of what it does and when to use it. *Help › Explanations on Hover* switches them off (the short tips stay) |
| **Channel colours** | automatic from the file: the channel name (GFP / AF488 / FITC → green, mCherry / RFP / AF568 / TRITC → red, DAPI / Hoechst → blue, Cy5 / AF647 / far red → magenta, CFP → cyan, YFP → yellow, or a laser line in the name: 405 / 488 / 561 / 640), else the display colour stored in the file (NIS-Elements, ZEN, LAS X LUT, ImageJ LUT, OME) or the emission / excitation wavelength; brightfield gray. Two channels with the same colour: the second gets the nearest free one (GFP + YFP → green + yellow). A colour chosen by hand stays (also for new images, in Classify and after reopening); *Image › Channel Colours from the File* takes the file's colours again. Projects of older versions: colours that were still the old default (red, green, blue … by position) are corrected, colours changed by hand are kept |
| **Channel labels** | *Names for* (above the channels) decides where a typed name is stored: **section** (every row of the section gets the same label), **this file** (all images of the file) or **all images** with this number of channels. The PDF uses the most specific one: section > file > all images. Right-click a section or a file → *Channel labels…* edits all channels in a table; ⚠ in the figure list marks sections whose rows are labelled differently |
| **Clipboard (Q)** | like *Copy to System* in Fiji: **Q** copies the image as it is shown — contrast and colours, at full resolution — to the clipboard, ready to paste (Ctrl+V) into PowerPoint, Word, Illustrator or Inkscape. Figure: the merge or the channel of the large view (the crop if it is on, exactly like the PDF panel); Analyze: the visible channels with the analysis overlay (the crop if there is one); Classify: the panels as arranged (merge on top). **Shift+Q** copies every channel and the merge side by side. Single channels: *Edit → Copy Channel to Clipboard*, or right-click the image or a panel of the preview. *Copied Images with Scale Bar* (Edit menu) draws the scale bar into copies |
| **Annotations** | the row *Annotate* above the preview: **arrow**, **arrowhead**, **line**, **box**, **ellipse**, **text** – pick a tool and draw on a panel of the preview (drag; a click places a default arrowhead / box; text: click and type). Colour, size and *on all panels / the merge only / the clicked panel* for new annotations; **Esc** stops drawing. Without a tool: click an annotation to select it, drag to move, **Del** deletes, double-click edits a text, right-click changes colour, size, dashed, direction or where it is shown. Annotations belong to the image (stored in image pixels), so every panel of that image shows them at the same structure, in the preview, the PDF, PowerPoint, the layout editor, the layout preview and on the clipboard (**Q**); sizes are relative to the panel like the scale bar. **Ctrl+Z** undoes every change. |
| **Zoom panel** | an enlarged part of the image as an extra panel after the merge, framed in the merge in the same colour (the classic inset). Zoom tool (magnifier in the *Annotate* row): drag a square on a channel panel or the merge; a click moves the zoom there; without a tool drag the frame in the merge to move it. Right panel *Zoom*: on / off, edge length (µm), colour, frame in the merge only or in all panels. The title shows the magnification (*Zoom (4×)*), the panel has its own scale bar (the figure's length if it fits, else a shorter round one). Annotations drawn on the zoom panel land at the same structure in the other panels. Belongs to the image like the annotations; in preview, PDF, layout preview and clipboard. |
| **Scale bar** | *Scale bar for* (above the scale bar settings, also *Edit → Scale Bar For*): **Each panel separately** (every panel keeps the scale bar it was added with; *Replace* changes one panel), **Same for each section** (one scale bar per section — the controls edit the active section) or **Same for all panels** (one scale bar for the whole figure: a change applies to every panel and to new ones). A note under the controls warns when the panels have different scale bars. Switching back to *Each panel* keeps what every panel showed (Ctrl+Z restores the earlier values) |
| **Different channel counts** | images with different numbers of channels can be combined in one PDF. Each channel count keeps its own settings (channels with the same name start with the same color); *PDF → Columns* decides whether the same channel stays in the same column or the merge is aligned on the right. Classify and Analyze work on one channel count at a time — double-click an image with another count to switch |
| **Classify** | **→**/**1** first category, **←**/**2** second, **3–9** more, **X** exclude, **U** undo, **Enter**/**Space** next image |
| **Classify panels** | the channel panels arrange themselves to be as large as possible in the window — e.g. four channels as a **2 × 2 grid**, in a wide window one row — with the **merge centred on top** (*Merge* in the toolbar or **Shift+M** switches it on / off). The channel name is shown small at the top of each panel, in the colour of the channel. **Display** (toolbar, *Settings → Display* or **I** to switch): *Color* (channels in their colour on black), *Gray* (channels in gray, merge in colour), *Inverted gray* (dark signal on white) or *Inverted color* (the channel colour on white, merge inverted) — copies (Q) and the PDF report use the same display. *Settings → Panels* (or the arrow next to *Display*): *Automatic*, *One row*, *Grid, 2 columns*, *Grid, 3 columns*. Zooming (Ctrl+wheel) or moving one panel shows the same area in all panels; **Q** copies the panels as arranged, **Shift+Q** as one row |
| **Several categories per image** | *Settings → Categories → Several categories per image* (or *Classify* menu): the category keys (and buttons) switch a category **on / off** for the image without moving on — e.g. *Positive* **and** *Dividing* — and **Enter** or **Space** goes to the next image. **U** undoes the last switch, **X** marks the image as excluded. The summary counts every category per sample (N = images with at least one category, so the % can add up to more than 100 %); `classification_results.csv` shows *Positive + Dividing* in *Label* plus one 0/1 column per category; the PDF report groups the combinations separately. Switching it off keeps the labels |
| **Comments & report** | Classify: **C** writes a comment for the image (Enter saves and continues, ✎ marks commented images). **Ctrl+E** / *PDF report…*: every image as shown, with its label and comment, grouped by sample or label, summary per sample on page 1. Comments are also in `classification_results.csv` |
| **Several figures** | the *⋯* button next to the figure name: *New figure* starts another PDF layout in the same project (the old one stays selectable), *Duplicate*, *Rename*, *Clear figure* (all panels, optionally also the section headings; Ctrl+Z undoes), *Delete* |
| **Samples** | each sub-folder (or file) is one sample; right-click → *Set sample name…* to group differently |
| **Analyze – workflow** | Like Imaris: **1. Where to analyze** (left, under the Explorer) — exactly one of three, never a mix: **Whole image** (everything in the picture), **Crop** (one square with its edge length in µm, the same size in every image: click the image to set its centre (**F**), drag to move, **+** / **−** change the size, **Z** zooms to it, *From Figure* takes the crop of the Figure mode; automatic thresholds are found inside the square, as if the image had been cropped first) or **ROIs** (shapes you draw around cells / nuclei with **R** / **E** / **G**; one result per ROI or all ROIs together; thresholds come from the whole image). Rule of thumb: a number per image → whole image or crop, a number per cell → ROIs. Placing a crop switches to *Crop*, drawing a ROI to *ROIs*; whatever is not analyzed is shaded, the blue line *Analyzed now: …* says what is used, and *Which one?* opens a comparison table. A crop and ROIs can both stay on an image — only the chosen kind is used. **2. Analysis** (right): click a tile (*Contact sites*, *Colocalization*, *Objects*, *Intensity*, *Rim enrichment*, *Line profile*) and follow the numbered steps with *Next* — every change is shown live on the image (legend above the image). **3. Results**: *Add to results* writes the numbers into the *Results* table below the image, *All images…* runs the analysis on the whole project |
| **Analyze – display** | each channel has its own histogram: drag the black / white lines, double-click = auto for this channel, the check box shows / hides the channel. *Noise:* sets how much background noise the auto contrast removes — in all modes (presets and *Auto Contrast Settings…*; also in the *View* menu and on the arrow of every *Auto* button) |
| **Analyze – keys** | **Q** / **Shift+Q** copy the image / all channels to the clipboard, **V** move (and move / resize ROIs), **F** crop (**+** / **−** size, **Z** zoom to it), **R** / **E** / **G** rectangle / ellipse / polygon ROI, **L** line profile, **K** contact sites, **C** colocalization, **Ctrl+M** intensity, **Ctrl+Shift+M** objects (each adds the result of this image), **Ctrl+Shift+B** batch |
| **Contact sites** | Analyze → *Contact sites* (**K**): contact sites between two channels exactly as in the Fiji macros — optional rolling-ball background subtraction, Gaussian blur, ImageJ auto-threshold per channel (Otsu, Triangle, Li, Moments, MaxEntropy, Yen, Huang, Default), contacts = overlap of both masks. 2D on a plane or projection, **3D** with the source *Whole Z-stack (3D)* (stack histogram, z-sigma = σ·pixel/Z step, 26-connected sites). Whole image / crop, ROIs together or each ROI. Table: area / volume of A, B and the contacts, % of A and B in contact, number and mean size of the sites (≥ *min*), thresholds. Changing a setting updates the overlay live (white = counted sites, orange = smaller than *min*). *Save QC* writes `_contacts.tif` and `_QC_overlay.tif`; batch analysis does all images (CSV per image and sample + QC images) |
| **Search functions** | **Ctrl+F** (or the magnifier in the toolbar): type what you are looking for — in English or German (*Kontaktstellen*, *Kolokalisation*, *Dekonvolution*, *Bericht* …). Finds every function, the settings sections and the figures; **Enter** runs it and switches to the right mode first |
| **3D** | **Ctrl+3**: rotate with the left mouse button, zoom with the wheel. **Region**: the whole image, or the crop of the Figure / Analyze mode (opens with the crop that is set; small crops in full resolution). **Trim**: X / Y / Z sliders cut away the edges (yellow box). **Cut plane**: any orientation (*Tilt* 0–180°, *Turn* 0–360°, presets XY / XZ / YZ) and *Position*; removes the front or the back side of the volume or keeps only a slab of a given thickness (magenta outline). **Section** tab: the image in the cut plane (oblique slice, mouse wheel moves the plane). **Orthogonal views**: wheel scrolls through the planes (over XY: Z, over YZ: X, over XZ: Y), ↑ / ↓ = Z, slider, Ctrl + wheel zooms; the cut plane is drawn in. **Q** copies the view to the clipboard, *Snapshot* saves it as PNG |
| **Tables** | **Ctrl+Shift+D** (toolbar *Tables*): results of this session and every CSV of the project folder (batch analysis, classification, profiles). Click a header to sort, type to filter, select cells for mean / SD / SEM, **Ctrl+C** copies for Excel / Prism, double-click a row opens its image |
| **Deconvolution** | *Tools → Deconvolution…* (or right-click images → *Deconvolve…*): Richardson–Lucy with total-variation regularisation (or plain Richardson–Lucy) with a theoretical Gibson–Lanni PSF — NA, immersion, widefield/confocal, pinhole and wavelengths are read from the file — or a measured bead PSF. *Preview* shows a region, the PSF and its FWHM first. Results: 32-bit OME-TIFF (all channels, calibrated) in `Deconvolution`, added to the project with the same sample; the PSFs used and a report with all parameters, a methods paragraph and references |
| **Export TIFF** | **Ctrl+T** plane, **Ctrl+Shift+T** crop, **Ctrl+B** batch (MIP / planes / stacks) |

All shortcuts: **F1** in the program.

**Saving:** projects are saved automatically after every change. **Ctrl+S** saves right away;
**File → Save Project As…** (Ctrl+Shift+S) stores the project as its own `.doma` file, e.g. a
version before larger changes. Double-click a `.doma` file (or File → Open Project) to go back to
that version; the working project it replaces is kept in `Project_Backups`.

**Updates:** the installed program remembers the folder it was installed from. When new files
are placed there, DOMA shows *Update available* at the bottom right (or use *Help → Check for
Updates…*): one click saves the project, rebuilds and installs the new version and starts DOMA
again.

Projects are saved automatically as `figure_session.json` in the output folder
(default: `Figure_Output` next to the data).

**Project library:** DOMA also keeps a copy of every project in its own folder on this
computer – `%LOCALAPPDATA%\DOMA\Projects` on Windows (`~/Library/Application Support/DOMA/Projects`
on macOS), one file per project named `<date>_<project name>.doma`. Installing, updating or
uninstalling DOMA does not touch it. *File → Project Library…* (**Ctrl+Alt+O**) lists all
projects with their date, the drive their images are on and its state; the start screen and
*File → Recent Projects* show the newest ones. If the drive with the images is not connected,
the project still opens – figure list, labels, results, annotations and plate plan are there, the
Explorer marks the folders *not connected*, and the images appear by themselves as soon as the
drive is connected. If Windows gives the drive another letter (E: → F:), DOMA recognises it by its
name and offers to update the paths. A network share that does not answer (e.g. the institute's
server without VPN) never freezes DOMA: the lists appear at once and show *not reachable* after a
moment. *Change folder…* moves the library elsewhere (e.g. into
OneDrive to have it on every computer); *Remove from library* only removes the copy.

## Deconvolution – methods

* **Richardson–Lucy** (Richardson 1972, J Opt Soc Am 62:55; Lucy 1974, Astron J 79:745) with a constant
  background *b* in the image model: *f* ← *f* · Hᵀ[*g* / (H*f* + *b*)]; initial estimate = background-subtracted image.
* **Total-variation regularisation** (Dey et al. 2006, Microsc Res Tech 69:260):
  *f* ← *f* · Hᵀ[*g* / (H*f* + *b*)] / (1 − λ div(∇*f*/|∇*f*|)), λ = 0.002 by default.
* **PSF**: scalar Gibson–Lanni model (Gibson & Lanni 1991, J Opt Soc Am A 8:1601) with the refractive-index
  mismatch between immersion and sample at the given depth; confocal PSF = excitation PSF × (emission PSF ⊗ pinhole).
  Or a measured PSF (bead Z-stack; background-subtracted, resampled to the voxel size, centred, unit sum).
* **Background** (automatic): 5th percentile of the mean intensities of 8 × 8-pixel blocks.
* Borders: symmetric mirroring by the PSF half-width; FFT convolution (SciPy); large stacks in overlapping XY tiles.
* Validation: identical (≤ 2·10⁻⁶) to an independent double-precision implementation; flux preserved;
  PSF widths match the theoretical values (e.g. widefield NA 1.4: 191 nm lateral vs 0.51 λ/NA = 189 nm).

## Contact sites – methods

Re-implementation of a typical Fiji contact-site workflow (2D single plane and 3D Z-stack: background,
blur, threshold, AND of two masks, particle analysis) as line-by-line ports of the ImageJ 1.54 source code:

* **Background** (optional): rolling ball (Sternberg 1983, Computer 16:22) as in *Process › Subtract
  Background…* — 3 × 3 mean pre-smoothing, image shrinking for radii > 10 px, every plane separately.
* **Blur** (optional): ImageJ Gaussian kernel (accuracy 0.0002 for 16-bit, 0.002 for 8-bit) in X and Y; for
  Z-stacks additionally in Z with σ_z = σ · pixel size / Z step (*Gaussian Blur 3D…*). 8/16-bit images are
  rounded after every step like in ImageJ.
* **Threshold**: ImageJ *AutoThresholder* (Landini) on the 256-bin histogram used by
  `setAutoThreshold("<method> dark")` — for 3D the histogram of the whole stack (`… dark stack`).
  Foreground = brighter than the threshold.
* **Contact sites** = pixel/voxel-wise AND of the two masks; connected sites 8-connected in 2D
  (*Analyze Particles*) and 26-connected in 3D (*3D Objects Counter*); sites smaller than *min* are not
  counted. *contact* columns contain the counted sites, *overlap* columns all overlapping pixels.
* **Validation** against ImageJ 1.54 itself: thresholds and masks of all eight methods identical on 8-,
  16- and 32-bit images (2D and stacks, 264 cases); rolling ball and Gaussian blur bit-identical; complete
  results of the equivalent Fiji workflows (areas, volumes, percentages, numbers and mean sizes of the sites)
  identical on 2D and 3D test data with five parameter sets.

## Run from source (developers)

```
python -m pip install -r requirements.txt
python doma.py [files or folders]
```

## Licence

DOMA is free software: you can redistribute it and/or modify it under the terms of the
**GNU General Public License, version 3 or (at your option) any later version** (see
[`LICENSE`](LICENSE)). It is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR
PURPOSE. The components DOMA uses and their licences are listed in
[`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md).

## Terms of use / disclaimer

DOMA (including PLATO) is free research software, provided **as is, without any warranty** –
in particular without warranty that results are correct, complete or fit for a purpose. It is
not a medical device and must not be used for diagnosis or therapy. You alone are responsible
for choosing suitable settings, for checking and validating every result before you rely on it,
and for all conclusions, publications and decisions based on it. To the fullest extent permitted
by law, the author is not liable for any damage arising from its use (e.g. incorrect results,
data loss, consequences for experiments, publications or theses); liability for intent or gross
negligence, for injury to life, body or health, and mandatory statutory liability remain
unaffected. There is no claim to support or updates. The full terms are under *Help › About*;
DOMA asks you to accept them once at the first start.
