"""Explanations shown on hover (Help › Explanations on Hover). See helptips.py for the keys.

Style: what the control does, when to use it, and what to watch out for – in one to three
short sentences. The short tooltip of the control (shortcut, value) is shown above it."""

HELP = {
    # =====================================================================================
    # Toolbar / modes
    # =====================================================================================
    "action:mode_fig": "Builds publication figures: every image becomes a row of panels "
        "(single channels + merge) with crop, contrast, scale bar and labels, exported as a "
        "vector PDF. Use it when you want to show images.",
    "action:mode_cls": "Blind, fast scoring of images by key press (e.g. positive / negative). "
        "DOMA counts N and % per sample and writes a CSV and a PDF report.",
    "action:mode_ana": "Quantification: colocalization, intensities, object counts, contact "
        "sites, rim enrichment, line profiles and counting over time – on the whole image, a "
        "crop or ROIs, for one image or all (batch).",
    "action:mode_plan": "Plates & Slides: the plate plan (samples, conditions and stainings of "
        "the wells), the slide storage and the staining library \u2013 pages without images.",
    "action:slides": "Virtual slide storage for all experiments: which coverslip (from which "
        "well, with which staining) is mounted on which slide, and in which box and slot.",
    "action:plato": "Opens PLATO, the IN Cell Developer plate analysis, as a page of the DOMA "
        "window. Samples can come from the plate plan.",
    "action:mode_plato": "PLATO mode: the IN Cell Developer plate analysis (objects per well, "
        "sizes, statistics, graphs) inside DOMA; its menus are under PLATO in the menu bar. "
        "PLATO › Plate Plan takes the samples from the plate plan. Part of DOMA, nothing to "
        "install.",
    "action:t_next": "Next time point of a time-lapse file (also Shift + mouse wheel).",
    "action:t_prev": "Previous time point of a time-lapse file (also Shift + mouse wheel).",
    "MainWindow.t_slider": "Time point of a time-lapse file – a second axis next to Z. The "
        "panel you add keeps this time point (caption, PDF, TIFF export). Shift + mouse wheel, "
        "Shift + ← / → or , / . step through the time points.",
    "AnalyzeView.t_slider": "Time point of a time-lapse file. Every analysis uses the time "
        "point shown; the result rows name it (e.g. 'Current Z plane Z3 T4'). Shift + mouse "
        "wheel steps through the time points.",
    "ClassifyView.t_slider": "Time point of a time-lapse file (Shift + mouse wheel). The label "
        "belongs to the whole image, whatever time point you look at.",
    "action:samples": "One table with every image: sample, condition, well, plate and time "
        "point. Tables, graphs and the counting over time group by these names.",
    "action:tour": "A guided tour through the current mode: it highlights each part of the "
        "window and explains it. Good for a first start or after an update.",
    "action:guide": "The user guide with a chapter for every mode and workflow, searchable.",
    "action:search": "Type what you want to do (English or German) – DOMA lists matching "
        "functions, settings and figures and runs the one you pick. The fastest way to find "
        "anything.",
    "action:help": "All keyboard shortcuts of the current mode at a glance.",
    # =====================================================================================
    # File
    # =====================================================================================
    "action:new": "Closes the current project (it stays saved in its output folder) and "
        "starts an empty one.",
    "action:open_folder": "Adds a folder to the Explorer: every ND2, LIF, CZI and TIFF file in "
        "it (and its sub-folders) becomes part of the project. Sub-folder names are used as "
        "sample names.",
    "action:open_files": "Adds single image files to the project.",
    "action:open_project": "Opens a saved project (.doma file or figure_session.json) with its "
        "figures, labels, ROIs and settings.",
    "action:save_project": "Saves the project now. DOMA also saves automatically after every "
        "change, so this is only needed for peace of mind.",
    "action:save_project_as": "Saves a copy of the project as its own .doma file – useful as a "
        "version before large changes. Double-click the file to open it again.",
    "action:check_updates": "Looks for a newer DOMA (in the folder it was installed from and in "
                            "the published versions) and installs it.",
    "action:update_auto": "At every start DOMA asks GitHub whether a newer version was "
                          "published and shows 'Update available' at the bottom right. Nothing "
                          "else leaves your computer. Switch it off here.",
    "action:update_now": "A newer DOMA is ready: click to install it (the project is saved "
        "first).",
    "action:remove_files": "Removes the selected files or folders from the project. The files "
        "on disk are not touched.",
    "action:refresh": "Scans the project folders again, e.g. after new images were saved there.",
    "action:collapse": "Collapses all folders in the Explorer.",
    "action:export": "Writes the figure as a PDF (vector text and scale bars, lossless images) "
        "into the output folder.",
    "action:open_pdf": "Opens the PDF you exported last.",
    "action:open_out": "Opens the output folder of this project (PDFs, CSV files, TIFF "
        "exports, analysis results).",
    "action:change_out": "Chooses another output folder for this project.",
    "action:quit": "Closes DOMA (the project is saved).",
    "action:exp_plane": "Saves the current plane or projection as a raw TIFF with all "
        "channels and the pixel size – opens calibrated in Fiji.",
    "action:exp_crop": "Saves the crop area (all channels, raw values, calibrated) as TIFF.",
    "action:exp_batch": "Exports many images at once: maximum projections, single planes or "
        "whole Z-stacks, optionally only the crop – as raw, calibrated TIFF files.",
    "action:copy_view": "Copies the image exactly as shown (contrast, colours) to the "
        "clipboard – paste it into PowerPoint, Word or eLabFTW.",
    "action:copy_row": "Copies all panels of the image side by side (channels + merge, with "
        "gaps) like a PDF row.",
    "action:copy_sb": "When on, copied images get the scale bar of the Figure settings drawn "
        "in.",
    # =====================================================================================
    # Edit / figure list
    # =====================================================================================
    "action:add": "Adds what the preview shows (crop, Z, contrast, colours, labels) as a new "
        "row of the figure.",
    "action:add_next": "Adds the row and jumps to the next image – fast for building a figure "
        "from many images.",
    "action:replace": "Replaces the selected row of the figure with the current preview, e.g. "
        "after changing the contrast.",
    "action:delete": "Removes the selected row from the figure (Ctrl+Z brings it back).",
    "action:fig_undo": "Undoes the last change of the figure list (add, delete, move, "
        "sections).",
    "action:fig_redo": "Redoes what was undone.",
    "action:fig_new": "Starts another figure in this project, e.g. a supplementary figure. "
        "Each figure has its own rows, sections and PDF title.",
    "action:fig_dup": "Copies the current figure, e.g. to try another layout.",
    "action:fig_rename": "Renames the current figure.",
    "action:fig_clear": "Removes all rows of this figure (Ctrl+Z restores them).",
    "action:fig_delete": "Deletes the current figure from the project.",
    "action:section": "Starts a new section with a heading (e.g. one per condition). New rows "
        "are added to it; sections can start on a new page.",
    # =====================================================================================
    # View / image
    # =====================================================================================
    "action:auto": "Sets black and white of every channel automatically (background + noise "
        "black, brightest pixels white). The way it works is set under View › Auto Contrast.",
    "action:range": "Fits the slider range to the intensities of this image – useful when the "
        "sliders are squeezed into a small part of the bar.",
    "action:fit": "Shows the whole image (or the whole crop).",
    "action:zoom_crop": "Zooms the large view to the crop.",
    "action:actual": "1 image pixel = 1 screen pixel: to judge sharpness and noise.",
    "action:zoom_in": "Zooms in.",
    "action:zoom_out": "Zooms out.",
    "action:show_left": "Shows or hides the Explorer on the left (more room for the image).",
    "action:show_right": "Shows or hides the settings panel on the right.",
    "action:prev": "Previous image of the project.",
    "action:next": "Next image of the project.",
    "action:z_up": "One Z plane up.",
    "action:z_down": "One Z plane down.",
    "action:mip": "Maximum intensity projection: every pixel shows its brightest value over "
        "the Z range. Good for overviews of a Z-stack; for colocalization use single planes.",
    "action:zstart": "The projection starts at the plane shown now.",
    "action:zend": "The projection ends at the plane shown now.",
    "action:crop": "Square crop of a fixed size in µm: click the image to place it, drag to "
        "move, + / − to change the size. All rows of a figure can use the same µm size.",
    "action:crop_bigger": "Makes the crop 10 % larger.",
    "action:crop_smaller": "Makes the crop 10 % smaller.",
    "action:exclude": "Marks the image as excluded (not used in the figure, batch exports and "
        "analyses that skip excluded images) and goes to the next one.",
    "action:view3d": "Opens the current Z-stack as a 3D volume with orthogonal views, cut "
        "planes, snapshots and turntable GIFs.",
    "action:pdf_preview": "Shows the PDF pages before exporting: page breaks, sizes and labels.",
    "action:clip": "Makes a short movie of the time series (or a fly-through of the Z stack) "
                   "as the image is shown: MP4, GIF or TIFF, with time stamp in s, min, h, "
                   "mm:ss \u2026, scale bar and title.",
    "action:export_pptx": "Saves the figure as a PowerPoint file: the same pages as the PDF, every "
                          "panel its own picture, titles as text, scale bars and annotations as "
                          "shapes you can still change. Asks for the slide size and where to save.",
    "action:layout": "Opens the layout editor: place the panels of this figure anywhere on a "
                     "page (e.g. a journal column), add panel letters and texts, and export as "
                     "PDF, PowerPoint or image.",
    "action:decon": "Deconvolution of Z-stacks (Richardson–Lucy) with a theoretical or "
        "measured PSF: sharper, less blurred images. Writes new OME-TIFF files and a methods "
        "report.",
    "action:tables": "All result tables of this project (measurements, colocalization, "
        "objects, classification, counting) in one viewer: sort, filter, statistics, graphs.",
    "action:bg_off": "Classic auto contrast: the darkest 0.1 % of the pixels are black – the "
        "background stays grey.",
    "action:bg_low": "Black = the background level: background just black, faint signal kept.",
    "action:bg_medium": "Black = background + 1 × its noise (default): a clean black "
        "background with little loss of faint signal.",
    "action:bg_high": "Black = background + 2 × noise: cleaner background, faint structures "
        "start to disappear.",
    "action:bg_max": "Black = background + 3 × noise: very clean, only clear signal remains.",
    "action:auto_settings": "Shows how the auto contrast found black and white for this image "
        "and lets you tune the method and values.",
    "action:sbmode_panel": "Every row keeps the scale bar it was added with.",
    "action:sbmode_section": "One scale bar setting per section (all its rows the same).",
    "action:sbmode_all": "One scale bar setting for the whole figure.",
    "text:Channel Colours from the File": "Sets the colour of every channel from the file "
        "again: from the channel name (GFP green, mCherry red, DAPI blue, Cy5 magenta …), the "
        "colour stored by the microscope software or the wavelength. Also resets colours you "
        "chose by hand.",
    "text:Explanations on Hover": "Shows these explanations when the mouse rests on a control. "
        "Switch it off when you know DOMA well – the short tips stay.",
    # =====================================================================================
    # Classify actions
    # =====================================================================================
    "action:cat0": "Gives the image the first category and goes to the next image.",
    "action:cat1": "Gives the image the second category and goes to the next image.",
    "action:cls_excl": "Excludes the image (e.g. debris, out of focus): it is not counted in "
        "N or %.",
    "action:cls_undo": "Takes back the last label and goes back to that image.",
    "action:cls_back": "Previous image, without changing labels.",
    "action:cls_skip": "Next image without labelling it – it stays open for later.",
    "action:cls_next": "Next image (with several categories per image: after switching its "
        "categories).",
    "action:cls_multi": "Allows several categories per image: the keys switch categories on / "
        "off, Enter goes on.",
    "action:cls_merge": "Shows the merge of all shown channels as an extra panel on top.",
    "action:cls_display": "Switches how the panels look: colour, grey, inverted grey, "
        "inverted colour. Grey often shows structures more clearly.",
    "action:cls_names": "Shows or hides sample and file names (blind scoring).",
    "action:cls_report": "PDF with every labelled image, its label and comment, grouped by "
        "sample or label, and a summary – for documentation or a second opinion.",
    "action:cls_comment": "Adds a note to this image (e.g. 'two cells'); it goes into the "
        "CSV and the report.",
    "action:cls_import": "Imports results of the old classification script (Ergebnisse.csv).",
    "action:cls_save": "Saves the summary (N and % per sample and category) as CSV.",
    "action:cls_reset": "Deletes all labels of the project – a CSV backup is written first and "
        "U undoes it.",
    # =====================================================================================
    # Analyze actions
    # =====================================================================================
    "action:ana_pan": "Move and zoom the image; ROIs can be selected and moved.",
    "action:ana_crop": "Analyze only a square part of the image (click to place, drag to "
        "move); switches 'Where to analyze' to Crop. Like the Figure crop – both can be the "
        "same.",
    "action:ana_rect": "Draw a rectangle ROI (region of interest). Drawing a ROI switches "
        "'Where to analyze' to ROIs: only the inside of your shapes is analyzed, one result "
        "per ROI.",
    "action:ana_ellipse": "Draw an ellipse ROI, e.g. around one cell or nucleus.",
    "action:ana_poly": "Draw a free polygon ROI: click the corners, double-click to close.",
    "action:ana_line": "Draw a line: the intensity of every channel along it is plotted below "
        "the image.",
    "action:ana_crop_bigger": "Makes the analysis crop 10 % larger.",
    "action:ana_crop_smaller": "Makes the analysis crop 10 % smaller.",
    "action:ana_zoom_crop": "Shows the crop large.",
    "action:ana_uncrop": "Removes the crop of this image: the whole image is analyzed again.",
    "action:ana_del": "Deletes the selected ROI or line (none selected: the last one drawn).",
    "action:ana_clear": "Deletes all ROIs and lines of this image (the crop stays).",
    "action:ana_copy": "Uses the crop and ROIs of this image for all images – e.g. the same "
        "region in every field of a batch.",
    "action:ana_coloc": "Colocalization of two channels: Pearson, Spearman, Manders M1/M2 with "
        "automatic (Costes) thresholds and overlap.",
    "action:ana_measure": "Area, mean, integrated density, min / max of every channel in the "
        "image, crop, ROIs or a mask.",
    "action:ana_objects": "Finds the objects of one channel (threshold + size filter) and "
        "measures each one – like Fiji's Analyze Particles.",
    "action:ana_contacts": "Contact sites: where the thresholded masks of two channels "
        "overlap – area or volume, number of sites and % of each channel in contact, 2D or 3D.",
    "action:ana_auto": "Auto contrast for the display (does not change the measured values).",
    "action:ana_fit": "Shows the whole image.",
    "action:ana_rim": "Rim enrichment: signal in a band on the border of every object divided "
        "by a ring outside – e.g. recruitment of a protein to a membrane.",
    "action:ana_profile": "Line profile: intensity of every channel along a line.",
    "action:ana_batch": "Runs the analysis with these settings on all (or the selected) images "
        "and writes one CSV per image and a summary per sample.",
    "action:ana_save": "Saves the results table below the image as CSV.",
    "action:ana_mask": "Saves the current mask as an 8-bit TIFF (0 / 255) – e.g. to check it "
        "in Fiji.",
    # =====================================================================================
    # Lab book menu (entries without an action key)
    # =====================================================================================
    "text:New Experiment Entry": "New lab book entry for an experiment: title, date, plates, "
        "protocol, stainings and results.",
    "text:Entry of Today": "Opens (or creates) the day entry of today – for notes and protocol "
        "steps that belong to no single experiment.",
    "text:Notebook": "The entry as one page: aim, notes, observations and everything that "
        "goes to eLabFTW.",
    "text:Plates": "The plate layouts of the entry: samples, conditions and stainings per well.",
    "text:Protocol": "What was done when: steps from templates with date and time.",
    "text:Staining": "Antibodies and dyes of each staining with dilutions and channels.",
    "text:Results": "Analyses linked to the entry (counting over time, PLATO) with tables, "
        "graphs and QC reports.",
    "text:Library (Stainings, Protocol Steps)": "Stainings and protocol steps you reuse – "
        "available in every entry.",
    "text:Copy Entry for eLabFTW": "Copies the entry with tables and colours – click into the "
        "main text of an eLabFTW experiment and press Ctrl+V.",
    "text:Send Entry to eLabFTW": "Creates the experiment in eLabFTW or updates it (only the "
        "DOMA part of the text is replaced). Needs your API key once.",
    "text:Open Entry in eLabFTW (Browser)": "Opens the linked eLabFTW experiment in the browser.",
    "text:eLabFTW Settings": "Address of your eLabFTW and your personal API key (stored "
        "encrypted).",
    "text:Save Entry as HTML": "Saves the entry as a web page with pictures – e.g. to attach "
        "it somewhere.",
    "text:Coverslips from Selected Wells": "Makes a coverslip for every selected well; it keeps "
        "sample, condition and staining and waits in the slide storage to be mounted.",
    "text:New Plate": "Adds a plate (6 to 384 wells) to the entry.",
    "text:Duplicate Plate": "Copies the plate with its layout, e.g. for the next replicate.",
    "text:Rename Plate": "Renames the plate.",
    "text:Delete Plate": "Deletes the plate from the entry (Ctrl+Z restores it).",
    "text:Open Plan File": "Opens a plate plan saved as a file (.json) as a new entry.",
    "text:Add Plates from File": "Adds the plates of a plan file to this entry.",
    "text:Save Plan As": "Saves the plates of the entry as a plan file (e.g. as a template).",
    "text:Export Plates as PDF": "The plate layouts as a printable PDF (colours and legend) – "
        "for the bench.",
    "text:Export Plates as CSV": "The plate layouts as a table (well, sample, condition, "
        "staining).",
    "text:Copy Plate as Picture": "Copies the current plate as a picture.",
    "text:Link Images to the Plates": "Gives every image the sample and condition of its well "
        "– by well name in the position / file names or in acquisition order.",
    "text:Error Log": "Opens the folder with DOMA's error reports (crash.log, errors.log) – "
        "useful when something went wrong.",
    "text:PLATO – IN Cell Plate Analysis": "Opens PLATO, the IN Cell Developer plate analysis, "
        "linked with the plate plan.",
    "text:Custom – black = background + 1 × noise": "Your own auto contrast setting from the "
        "Auto Contrast Settings dialog.",
    # =====================================================================================
    # Figure mode: settings panel
    # =====================================================================================
    "ChannelControl.cb_color": "Display colour of the channel in the preview, merge and PDF. "
        "DOMA takes it from the file (name, stored colour, wavelength); a colour you choose "
        "here stays.",
    "ChannelControl.ed_name": "The label printed above this channel's panel. Empty = the "
        "name from the file (grey). Where it is stored is set by 'Names for' above.",
    "ChannelControl.ck_single": "Show this channel as its own panel in the row. Switch it off "
        "for channels that only belong in the merge (e.g. DAPI).",
    "ChannelControl.ck_comp": "Use this channel in the merge panel.",
    "ChannelControl.ck_auto": "On: the Auto button sets the display range of this channel. "
        "Off: the channel is excluded from auto contrast – the range you set stays, in the "
        "Figure, Classify and Analyze mode (e.g. for a channel that must be shown with the "
        "same fixed range in all images, or a weak channel that Auto would over-stretch).",
    "ChannelRow.b_auto": "A: auto contrast sets the display range of this channel for every new "
        "image. Click to exclude the channel (–): its range then stays as you set it, for all "
        "images and in all modes. Double-clicking the histogram still does one auto contrast.",
    "ClassifyController.chan_rows[][auto]": "On: auto contrast sets the display range of this "
        "channel. Off: excluded from auto contrast – the range you set with the slider stays "
        "for every image (shared with the Figure and Analyze mode).",
    "ChannelControl.slider": "Display range: everything below the left handle is black, above "
        "the right handle full colour. Only the display changes – raw data and measurements "
        "stay untouched.",
    "ChannelControl.sp[lo]": "Raw intensity shown as black.",
    "ChannelControl.sp[hi]": "Raw intensity shown as full colour (saturated).",
    "MainWindow.cb_single": "How single-channel panels are drawn: in their colour, in grey "
        "(often clearer for fine structures) or inverted (dark signal on white). The merge "
        "stays in colour.",
    "MainWindow.cb_nav": "What the large view shows: the merge or one channel. Clicking a panel "
        "in the preview does the same.",
    "MainWindow.ck_roi": "Square crop in µm: click to place it, drag to move, + / − for the "
        "size. All rows can share the same µm size so cells look the same size in the figure.",
    "MainWindow.sp_side": "Edge length of the crop in µm.",
    "MainWindow.ck_mip": "Maximum projection over the Z range set below; off = the current "
        "plane only.",
    "MainWindow.sp_zmin": "First plane of the projection.",
    "MainWindow.sp_zmax": "Last plane of the projection.",
    "MainWindow.z_slider": "Current Z plane (mouse wheel over the image, ↑ / ↓).",
    "MainWindow.ck_sb": "Scale bar on or off.",
    "MainWindow.sp_sb": "Length of the scale bar in µm – state it in the figure legend.",
    "MainWindow.cb_sbpos": "Corner of the panel where the scale bar sits.",
    "MainWindow.cb_sbcol": "Colour of the scale bar (white on dark images, black on inverted "
        "ones).",
    "MainWindow.cb_sbmode": "Which rows share the scale bar settings: each row, each section "
        "or the whole figure.",
    "MainWindow.ck_sball": "Scale bar in every panel of the row; off = only in the merge (or "
        "the last panel).",
    "MainWindow.ed_cap": "Text on the left of this row in the PDF. Empty = automatic (file, "
        "series, Z).",
    "MainWindow.ed_comp_title": "Title of the merge panel (e.g. 'Merge' or 'GFP / DAPI').",
    "MainWindow.cb_scope": "Where a typed channel name is stored: for this section, this file "
        "or all images with this number of channels.",
    "MainWindow.b_labels": "All channel labels of this section or file in one table – fastest "
        "way to rename many channels.",
    "MainWindow.list_panels": "The rows of the figure, grouped in sections. Drag to reorder, "
        "double-click to edit a row, Del removes it.",
    "MainWindow.cb_figure": "The figures of this project (e.g. main figure, supplement); each "
        "has its own rows and PDF settings.",
    "MainWindow.ed_pdftitle": "Title printed on every PDF page; also the file name.",
    "MainWindow.ck_land": "Landscape pages (more panels per row).",
    "MainWindow.ck_secpage": "Every section starts on a new page.",
    "MainWindow.sp_rows": "Maximum rows per page; auto = as many as fit.",
    "MainWindow.cb_dpi": "Resolution for small crops: pixels are repeated exactly (no "
        "interpolation, no new values) to reach this dpi. The original pixels are never "
        "changed.",
    "MainWindow.ck_smooth": "Smooth (interpolated) pixels in the PDF instead of sharp squares – "
        "looks softer, but the pixels are no longer exact.",
    "MainWindow.ck_tcol": "Panel titles in the colour of their channel, matching the merge.",
    "MainWindow.ck_crops": "Also saves every crop as a raw, calibrated TIFF next to the PDF – "
        "for re-analysis or the journal's data requirements.",
    "MainWindow.cb_align": "How rows with different channels line up: same channel in the same "
        "column, or simply left-aligned.",
    "MainWindow.b_pdf_side": "Writes the figure as a PDF (Ctrl+E).",
    "MainWindow.preview": "The row as it will appear in the PDF. Click a panel to see it large; "
        "right-click to copy it. With an annotation tool (row above) you draw on the panels: "
        "arrows, boxes, text … Without a tool: click an annotation to select it, drag to move "
        "it, right-click for colour / size / where it is shown, Del deletes it.",
    "MainWindow.ed_filter": "Filters the Explorer by file or folder name.",
    "ExplorerPanel.ed_filter": "Type part of a file or folder name to show only matching "
        "images.",
    "ExplorerPanel.tree": "Folders, files and series of the project. Double-click opens an "
        "image; right-click for samples, channel labels, export and more.",
    "text:Section": "Starts a new section (e.g. one condition) – new rows go into it.",
    "text:Edit": "Loads the settings of the selected row into the preview, to change them.",
    "text:Replace": "Replaces the selected row with the current preview.",
    "text:Delete": "Deletes the selected item.",
    "text:Auto": "Auto contrast for all channels (A).",
    "text:Range": "Fits the slider range to this image's intensities (R).",
    "text:Table": "All channel labels of this section / file in one table.",
    "text:⋯": "New, duplicate, rename, clear or delete a figure.",
    "MainWindow.b_noise": "How strongly the auto contrast removes background noise. Click for "
        "presets and the detailed settings.",
    "AnalyzeController.b_noise": "How strongly the auto contrast removes background noise "
        "(display only, the measurements use raw data). Click for presets and settings.",
    # =====================================================================================
    # Classify mode
    # =====================================================================================
    "ClassifyView.cat_buttons[0]": "Gives the image this category and moves to the next image. "
        "The arrow key or number does the same.",
    "ClassifyView.cat_buttons[1]": "Gives the image this category and moves to the next image.",
    "ClassifyView.cat_buttons[Excluded]": "Excludes the image (debris, wrong focus): it is not "
        "counted.",
    "ClassifyView.ed_comment": "A note for this image; saved in the project, the CSV and the "
        "PDF report.",
    "ClassifyController.list_cats": "Your categories. Double-click renames; the first two have "
        "the arrow keys, the others 3–9.",
    "ClassifyController.table": "Summary per sample: N labelled images and % per category "
        "(excluded images are not counted).",
    "ClassifyController.ck_auto": "Auto contrast for every image. Switch it off to compare "
        "intensities between images (the same display range for all).",
    "ClassifyController.ck_mip": "Each image starts as maximum projection (M switches to single "
        "planes).",
    "ClassifyController.ck_blind": "Shuffles the order (reproducibly) and hides sample and file "
        "names – for unbiased scoring.",
    "ClassifyController.ck_merge": "Shows the merge of all shown channels above the channel "
        "panels.",
    "ClassifyController.ck_multi": "More than one category per image (e.g. 'GFP+' and "
        "'infected'): keys switch categories on / off, Enter goes on.",
    "ClassifyController.cb_layout": "How the channel panels are arranged; Automatic picks the "
        "largest panels for the window.",
    "ClassifyController.cb_view": "Colour, grey or inverted display of the panels (I switches).",
    "text:Plane": "This channel always shows the current Z plane, never the projection – for "
        "brightfield or DIC.",
    "text:Undo (U)": "Takes back the last label.",
    "text:Skip": "Next image without a label.",
    "text:‹ Back": "Previous image (or previous step).",
    "text:Import": "Imports results of the old classification script.",
    "text:Reset": "Deletes all labels of the project (with backup and undo).",
    "text:PDF report": "PDF with every image as shown here, its label and comment, and the "
        "summary per sample.",
    "text:+": "Adds a category.",
    "text:−": "Removes the selected category.",
    "text:Positive (→ / 1)": "Labels the image with the first category.",
    "text:Negative": "Labels the image with the second category.",
    "text:Exclude (X)": "Excludes the image from N and %.",
    "ChannelRow.ck": "Shows or hides this channel as its own panel.",
    "ChannelRow.hist": "Histogram with the display range: drag the left / right edge for black "
        "/ white. The dashed line marks the background level.",
    # =====================================================================================
    # Analyze mode – image, tools, region
    # =====================================================================================
    "AnalyzeView.tool_buttons[pan]": "Move / zoom the image and select ROIs (V). Mouse wheel "
        "changes Z, Ctrl + wheel zooms.",
    "AnalyzeView.tool_buttons[crop]": "Analyze only a square part of the image (F). Using it "
        "switches 'Where to analyze' (left) to Crop.",
    "AnalyzeView.tool_buttons[rect]": "Rectangle ROI (R): drag on the image. Drawing a ROI "
        "switches 'Where to analyze' (left) to ROIs.",
    "AnalyzeView.tool_buttons[ellipse]": "Ellipse ROI (E): drag on the image – good for single "
        "cells or nuclei.",
    "AnalyzeView.tool_buttons[poly]": "Polygon ROI (G): click the corners, double-click to close "
        "– for irregular shapes.",
    "AnalyzeView.tool_buttons[line]": "Line for an intensity profile (L).",
    "AnalyzeView.cb_source": "What is analyzed: one Z plane, the maximum projection, or the "
        "whole Z-stack in 3D (volumes instead of areas). Use single planes or 3D for "
        "colocalization – projections create false overlap.",
    "AnalyzeView.ck_overlay": "Shows the result on the image: masks, contact sites, "
        "colocalized pixels, counted objects.",
    "AnalyzeView.z_slider": "Current Z plane.",
    "AnalyzeView.ck_norm": "Scales every channel of the profile to 0–1, to compare the shape "
        "and position of peaks rather than their height.",
    "AnalyzeView.sp_width": "The profile averages this many pixels across the line – wider = "
        "less noise, but less sharp.",
    "AnalyzeView.b_rm_line": "Removes the line (Delete). Right-click: remove all lines of this "
        "image.",
    "AnalyzeController.ck_crop": "Analyze only the square crop (F). Off = the whole image.",
    "AnalyzeController.sp_crop": "Edge length of the analysis crop in µm.",
    "AnalyzeController.b_crop_fig": "Uses exactly the crop of the Figure mode – what you show is "
        "what you measure.",
    "AnalyzeController.cb_region": "What the numbers are calculated for (older projects).",
    "AnalyzeController.rb_where[image]": "The whole image is analyzed – every pixel of the "
        "picture. Use it when the whole field of view is your sample (overviews, many fields "
        "per condition). A crop or ROIs on the image are kept but not used.",
    "AnalyzeController.rb_where[crop]": "Only one square is analyzed. It has a fixed size in µm, "
        "so every image contributes the same area and the numbers are comparable; automatic "
        "thresholds are found inside the square only, as if the image had been cropped first. "
        "Use it for a number per image from a defined area, or to measure exactly what a "
        "figure shows (From Figure).",
    "AnalyzeController.rb_where[rois]": "Only the inside of the shapes you draw is analyzed "
        "(rectangle, ellipse, polygon); everything else is ignored and shaded. You get one "
        "result per ROI – use it for single cells or nuclei. Automatic thresholds are found "
        "from the whole image, so all ROIs of an image share them.",
    "AnalyzeController.cb_roi_mode": "One result per ROI: every shape is its own row in the "
        "table (e.g. one per cell). All ROIs together: the shapes are added up to one region "
        "with a single result per image.",
    "AnalyzeController.b_crop_move": "Switches to the crop tool: click the image to set the "
        "centre of the square, drag it to move it.",
    "AnalyzeController.b_where_help": "Opens a comparison of whole image, crop and ROIs: when to "
        "use which, where thresholds come from and how the results look.",
    "AnalyzeController.lbl_region": "What is analyzed right now on this image. If the image has "
        "no crop / no ROI yet, the whole image is used until you add one.",
    "AnalyzeController.list_rois": "ROIs and lines of this image. Right-click to rename, use as "
        "background or delete; Delete removes the selected one.",
    "AnalyzeController.tiles": "Choose the analysis; each one guides you step by step.",
    "TaskTiles.buttons[coloc]": "Do two channels overlap? Pearson (linear correlation), "
        "Spearman (rank), Manders M1/M2 (fraction of each channel in the other) and overlap.",
    "TaskTiles.buttons[measure]": "Area, mean intensity and integrated density of every channel "
        "– in the image, crop, ROIs or a mask.",
    "TaskTiles.buttons[objects]": "Find and count objects (e.g. cells, nuclei) in 2D or – "
        "with 'Whole Z-stack (3D)' – in 3D: number, area / volume, shape, intensities and "
        "nearest neighbour of each object. Results match Fiji (Analyze Particles, 3D Objects "
        "Counter, MorphoLibJ).",
    "TaskTiles.buttons[contacts]": "Where two channels touch / overlap: contact area or volume, "
        "number of contact sites and % in contact – e.g. organelle contact sites.",
    "TaskTiles.buttons[rim]": "Signal on the border of every object relative to a ring outside "
        "– e.g. a protein at a membrane.",
    "TaskTiles.buttons[profile]": "Intensity of every channel along a line – to show that two "
        "signals peak at the same place.",
    "TaskTiles.buttons[count]": "Objects per well and time point, survival over time per sample "
        "and condition – with QC pictures of every counted image.",
    "TaskPage.b_next": "Next step of this analysis.",
    "TaskPage.b_back": "Previous step.",
    "TaskPage.bar": "The steps of this analysis – click one to jump to it.",
    "text:① Channels": "Choose the two channels to compare.",
    "text:② Background": "Background and thresholds – they decide which pixels count.",
    "text:③ Results": "The numbers – add them to the results table or run all images.",
    "text:① Where": "Where to measure: image, crop, ROIs or a mask.",
    "text:① Mask": "The mask: which pixels belong to the objects.",
    "text:② Objects": "Separate and filter the objects.",
    "text:① Objects": "Which channel shows the objects and how they are found.",
    "text:② Rim": "Width of the rim band and the reference ring.",
    "text:① Draw": "Draw the line on the image.",
    "text:②": "Next step.",
    "text:③": "Step 3.",
    "text:④": "Step 4.",
    "text:⑤": "Step 5.",
    "text:Add to results": "Writes the numbers of this image into the table below the image.",
    "text:Add this image to the results": "One row for the image that is shown.",
    "text:Copy to all": "Uses the crop and ROIs of this image for every image of the project.",
    "text:Clear": "Deletes all ROIs of this image (the crop stays) – or empties the selection.",
    "text:Fit": "Shows the whole image or crop (H).",
    "text:Mask TIFF": "Saves the mask as TIFF (0 / 255).",
    "text:QC images": "Saves TIFFs of the masks and contact sites like the Fiji macro – to "
        "check or show the segmentation.",
    "text:Draw a line": "Then drag on the image (L).",
    "text:Remove lines": "Removes all lines of this image.",
    "text:Save CSV": "Saves the table as CSV.",
    "text:Copy": "Copies the table (or selection) – paste it into Excel or Prism.",
    "AnalyzeController.table": "Results of this session: one row per 'Add to results'. Copy, "
        "save as CSV or open in the table viewer.",
    "AnalyzeController.tbl_meas": "Measurements of the current image.",
    "AnalyzeController.ck_multi_line": "Keeps older lines when you draw a new one (to compare "
        "several profiles). Off = a new line replaces the old one.",
    # ---- colocalization
    "AnalyzeController.cb_a": "Channel A of the comparison (M1 = fraction of A overlapping B).",
    "AnalyzeController.cb_b": "Channel B of the comparison (M2 = fraction of B overlapping A).",
    "AnalyzeController.cb_bg": "Background subtracted before the calculation: none, a value, "
        "the lowest percentile or a background ROI. Background inflates Pearson otherwise.",
    "AnalyzeController.sp_bg": "Background value subtracted from every pixel.",
    "AnalyzeController.cb_thr": "Thresholds for Manders and the colocalized pixels. Costes finds "
        "them automatically and objectively (recommended); manual values for special cases.",
    "AnalyzeController.sp_ta": "Threshold of channel A: only pixels above it count for Manders.",
    "AnalyzeController.sp_tb": "Threshold of channel B.",
    "AnalyzeController.ck_coloc_mask": "Calculates only inside a mask (e.g. inside the "
        "cell), so the cytoplasm or background does not dilute the result.",
    "AnalyzeController.me_coloc": "The mask that limits the colocalization.",
    # ---- measure
    "AnalyzeController.ck_meas_mask": "Measures only inside a mask made from one channel (e.g. "
        "the cell signal).",
    "AnalyzeController.me_meas": "The mask that limits the measurement.",
    # ---- objects / mask editor
    "AnalyzeController.me_obj": "How the objects are found: channel, threshold, smoothing and "
        "minimum size.",
    "AnalyzeController.sp_obj_min": "Objects smaller than this are ignored (pixels; voxels of "
        "the 3D object in a Z-stack) – removes noise and debris.",
    "MaskEditor.cb_ch": "Channel the mask is made from (e.g. the cell or organelle marker).",
    "MaskEditor.cb_method": "How the threshold is found: Otsu (two clear populations), Triangle "
        "(small bright objects on a large background), Li (dim objects), percentile or a fixed "
        "value.",
    "MaskEditor.sp_value": "The threshold (fixed value) or percentile. The automatic value is "
        "shown in the tip.",
    "MaskEditor.sp_smooth": "Gaussian blur before thresholding – smoother, less noisy masks "
        "(0 = off).",
    "MaskEditor.ck_fill": "Fills holes inside objects, e.g. an organelle stained only at its "
        "membrane.",
    "MaskEditor.sp_min": "Pieces of the mask smaller than this (pixels) are removed.",
    # ---- contacts
    "AnalyzeController.cb_ct_a": "First channel of the contact sites.",
    "AnalyzeController.cb_ct_b": "Second channel of the contact sites.",
    "AnalyzeController.cb_ct_ma": "Threshold method for channel A – the same methods as Fiji's "
        "setAutoThreshold, so results match the Fiji macro.",
    "AnalyzeController.cb_ct_mb": "Threshold method for channel B.",
    "AnalyzeController.sp_ct_va": "Threshold value of A (for a fixed threshold).",
    "AnalyzeController.sp_ct_vb": "Threshold value of B (for a fixed threshold).",
    "AnalyzeController.sp_ct_sigma": "Gaussian blur against noise before thresholding.",
    "AnalyzeController.sp_ct_roll": "Rolling-ball background subtraction (like Fiji's Subtract "
        "Background); the radius should be larger than the structures.",
    "AnalyzeController.sp_ct_min": "Contact sites smaller than this are not counted (pixels in "
        "2D, voxels in 3D).",
    # ---- rim
    "AnalyzeController.me_rim": "The objects whose border is measured (e.g. a "
        "membrane or organelle mask).",
    "AnalyzeController.cb_rim_ch": "Channel measured at the border, e.g. a protein that "
        "may be recruited to the membrane.",
    "AnalyzeController.sp_rim": "Width of the band centred on the object border.",
    "AnalyzeController.sp_gap": "Gap between the rim and the reference ring, so the two do not "
        "overlap.",
    "AnalyzeController.sp_ref": "Width of the reference ring outside the object (the "
        "cytoplasm around it). Enrichment = rim ÷ reference.",
    # ---- counting
    "AnalyzeController.cb_cnt_ch": "Channel in which the objects are counted (e.g. GFP "
        "cells).",
    "AnalyzeController.cb_cnt_m": "Threshold method: automatic (Otsu, Triangle, Li, Mean), a "
        "percentile or a fixed value. A fixed value keeps all time points comparable.",
    "AnalyzeController.sp_cnt_v": "Threshold value (Manual) or percentile (Percentile).",
    "AnalyzeController.sp_cnt_smooth": "Gaussian blur before the threshold, against noise.",
    "AnalyzeController.sp_cnt_bg": "Removes uneven background (rolling ball). The radius must "
        "be larger than the objects.",
    "AnalyzeController.sp_cnt_min": "Smaller objects are ignored (debris, noise), in µm².",
    "AnalyzeController.sp_cnt_max": "Larger objects are ignored (clumps, cells).",
    "AnalyzeController.ck_cnt_split": "Separates round objects that touch, so two cells "
        "lying together count as two.",
    "AnalyzeController.sp_cnt_t": "Time point of a time-lapse file that is shown and previewed.",
    "AnalyzeController.ck_cnt_dead": "Objects positive in a dead stain (e.g. PI, SYTOX) count as "
        "dead – survival then uses only the living ones.",
    "AnalyzeController.cb_cnt_dch": "Channel of the dead stain.",
    "AnalyzeController.cb_cnt_dm": "How the dead-stain threshold is found.",
    "AnalyzeController.sp_cnt_dv": "Dead-stain threshold or percentile.",
    "AnalyzeController.cnt_samples": "Which sample and condition is in which well – these names "
        "label the curves.",
    "WellSamples.tbl": "Every well with its sample and condition. Type into a cell (several rows "
        "selected: all of them), paste a column from Excel, Delete clears.",
    "text:From plate plan": "Takes sample and condition of every well from a plate of the "
        "plate plan.",
    "text:Wells from names": "Reads the well (A01, B3 …) from the position or file names.",
    "text:All images": "The full table of every image with sample, condition, well and time.",
    "text:Refresh": "Reads the images again.",
    "text:Check": "Shows how the images are grouped into wells and time points before you "
        "count.",
    "text:Count all wells over time": "Counts every well at every time point with these "
        "settings, then shows survival curves, bars, a plate heat map and the QC pictures.",
    "text:Samples, wells times": "The table of samples, wells and time points of all images.",
    # =====================================================================================
    # 3D view
    # =====================================================================================
    "Volume3DWindow.region_buttons[whole]": "Loads the whole image (reduced to the quality "
        "below).",
    "Volume3DWindow.region_buttons[figure]": "Loads only the Figure crop – small, so in full "
        "resolution.",
    "Volume3DWindow.region_buttons[analyze]": "Loads only the Analyze crop.",
    "Volume3DWindow.cb_quality": "XY resolution of the volume. Higher = sharper but slower and "
        "more memory; Z is always complete.",
    "Volume3DWindow.cb_mode": "Additive (glow): bright structures add up like fluorescence – "
        "good overview. Translucent: closer structures hide those behind – better depth "
        "impression.",
    "Volume3DWindow.sl_opacity": "How opaque the volume is. Lower = see deeper into the stack.",
    "Volume3DWindow.sl_gamma": "Left = also show dim structures, right = only bright ones.",
    "Volume3DWindow.sp_zscale": "Stretches the volume along Z for display only. 1 = true "
        "proportions (from the Z step in the file). Values above 1 make thin stacks look "
        "deeper; data and measurements do not change.",
    "Volume3DWindow.ck_box": "Shows the outline of the volume.",
    "Volume3DWindow.cb_bg": "Black or white background (white for slides / print).",
    "Volume3DWindow.ck_plane": "Shows the section plane inside the 3D view.",
    "Volume3DWindow.ck_cut": "Cuts the volume along the plane – to look inside a cell or "
        "nucleus.",
    "Volume3DWindow.cb_cutmode": "Which part is removed: the front, the back, or everything "
        "except a slab around the plane.",
    "Volume3DWindow.sp_slab": "Thickness of the slab that is kept.",
    "Volume3DWindow.sl_pos": "Moves the plane through the volume.",
    "Volume3DWindow.sl_tilt": "Tilts the plane (0° = horizontal like a Z plane, 90° = vertical).",
    "Volume3DWindow.sp_tilt": "Tilt of the plane in degrees.",
    "Volume3DWindow.sl_turn": "Turns the plane around the Z axis.",
    "Volume3DWindow.sp_turn": "Rotation of the plane in degrees.",
    "Volume3DWindow.sl_z": "Z plane of the XY view.",
    "Volume3DWindow.sp_frames": "Number of frames of the turntable GIF (more = smoother, larger "
        "file).",
    "Volume3DWindow.gl": "The 3D volume: drag to rotate, wheel to zoom, Shift + drag to move.",
    "text:Top": "View from above (like the microscope).",
    "text:Front": "View from the front (Z vertical).",
    "text:Side": "View from the side.",
    "text:3D": "Oblique 3D view.",
    "text:Snapshot (PNG)": "Saves the 3D view as a picture.",
    "text:Turntable GIF": "One full rotation as an animated GIF – for talks.",
    "text:Reset trim": "Shows the whole volume again.",
    "text:XY": "Section plane horizontal (like a Z plane).",
    "text:XZ": "Vertical section along X.",
    "text:YZ": "Vertical section along Y.",
    "label:X": "Keeps only this part of X (drag the ends).",
    "label:Y": "Keeps only this part of Y.",
    "label:Z": "Keeps only this part of Z – e.g. to remove planes above the cell.",
    # =====================================================================================
    # Lab book
    # =====================================================================================
    "LabbookPage.b_new": "New entry for an experiment (Ctrl+N).",
    "LabbookPage.b_day": "The entry of today – notes and protocol steps of the day.",
    "LabbookPage.ed_find": "Searches titles, IDs, samples and tags of all entries.",
    "LabbookPage.tree": "All entries, newest first, by month. Click to open; right-click to "
        "duplicate or delete.",
    "LabbookPage.b_slides": "All slide boxes of all experiments.",
    "LabbookPage.b_lib": "Stainings and protocol steps you reuse.",
    "PlanPage.ed_title": "Title of the plate plan / experiment (shown with its coverslips in "
        "the slide storage).",
    "PlanPage.ed_id": "Your experiment number (optional), e.g. from your lab book.",
    "PlanPage.ed_date": "Date of the experiment.",
    "PlanPage.ed_author": "Who did it; remembered for new entries; its initials start the "
        "slide labels.",
    "PlanPage.b_nav[notebook]": "The whole entry as one page (Alt+1).",
    "PlanPage.b_nav[plates]": "Plate layouts (Alt+2).",
    "PlanPage.b_nav[protocol]": "Protocol steps with time (Alt+3).",
    "PlanPage.b_nav[staining]": "Antibodies and dyes (Alt+4).",
    "PlanPage.b_nav[results]": "Results and QC reports (Alt+5).",
    "PlanPage.b_elab": "Sends the entry to eLabFTW (with API key) or copies it for pasting.",
    "PlanPage.b_elab_more": "eLabFTW options: send, copy, open in the browser, unlink, settings.",
    "PlanPage.lbl_elab": "When the entry was last sent to eLabFTW.",
    "PlanPage.tabbar": "The plates of this entry; double-click renames, + adds one.",
    "PlanPage.cb_fmt": "Plate format (6 to 384 wells).",
    "PlanPage.plateview": "Drag to select wells (or click row / column headers), type a name + "
        "Enter to assign it. Ctrl+C / Ctrl+V copy blocks, X excludes, Ctrl+Z undoes.",
    "PlanPage.b_layer[s]": "Layer 1: what is in the well (cell line, strain …). Tab "
        "switches layers.",
    "PlanPage.b_layer[c]": "Layer 2: what is done to it (treatment, concentration, time).",
    "PlanPage.b_layer[t]": "Layer 3: the staining of the coverslip.",
    "PlanPage.ed_name": "Type a name and press Enter: the selected wells get it (in the current "
        "layer).",
    "PlanPage.lst": "Names used in this layer – click one to assign it to the selected wells; "
        "right-click for the colour.",
    "PlanPage.box_fill": "Fills many wells at once with a list of names.",
    "PlanPage.ed_fill": "One name per line, e.g. your samples in order.",
    "PlanPage.cb_fillmode": "How the names are laid out: per row, per column, or with n "
        "replicates side by side / one below the other.",
    "PlanPage.sp_rep": "Number of replicates per name.",
    "PlanPage.box_dil": "Dilution series: every column (or row) of the selection gets the next "
        "concentration.",
    "PlanPage.sp_dil_start": "Highest (first) concentration.",
    "PlanPage.sp_dil_f": "Dilution factor between steps (1 : 2 = halving).",
    "PlanPage.ed_dil_unit": "Unit of the concentration.",
    "PlanPage.ed_dil": "Name of the compound (e.g. LLOMe).",
    "PlanPage.cb_dil_dir": "Direction of the series.",
    "PlanPage.ck_dil_ctrl": "The last column / row gets 0 (control).",
    "PlanPage.tbl_sum": "Summary: every sample / condition with its wells and replicates.",
    "PlanPage.b_cs": "One coverslip per selected well – it keeps sample, condition and staining "
        "and waits in the slide storage to be mounted.",
    "text:+ Plate": "Adds a plate.",
    "text:Fill selection": "Fills the selected wells (or the whole plate) with the names in "
        "order.",
    "text:Apply to selection": "Applies the dilution series to the selected wells.",
    "text:Exclude": "Marks the selected wells as excluded (X) – e.g. contaminated.",
    "text:Link images": "Gives the images the sample and condition of their well.",
    "text:Samples": "Shows the sample layer.",
    "text:Conditions": "Shows the condition layer.",
    "text:Stainings": "Shows the staining layer.",
    "text:All layers": "Shows all layers at once (sample fill, condition ring, staining dot).",
    "text:File / Export": "Plan files, PDF / CSV export and pictures of the plates.",
    "text:Undo": "Undoes the last change (Ctrl+Z).",
    "text:Redo": "Redoes the last undone change (Ctrl+Y).",
    # ---- notebook
    "NotebookPage.texts[aim]": "Aim / hypothesis of the experiment – the first part of the "
        "eLabFTW text.",
    "NotebookPage.texts[notes]": "Notes during the experiment.",
    "NotebookPage.texts[results]": "Observations and results in your words.",
    "NotebookPage.checks[overview]": "Includes the overview (date, author, samples, conditions).",
    "NotebookPage.checks[plates]": "Includes the plate layouts as coloured tables.",
    "NotebookPage.checks[picture]": "Includes a picture of each plate.",
    "NotebookPage.checks[replicates]": "Includes the replicate table (wells per sample / "
        "condition).",
    "NotebookPage.checks[protocol]": "Includes the protocol steps.",
    "NotebookPage.checks[staining]": "Includes antibodies and dyes.",
    "NotebookPage.checks[slides]": "Includes which coverslip is on which slide and where it is "
        "stored.",
    "NotebookPage.checks[results]": "Includes the observations text.",
    "NotebookPage.checks[analyses]": "Includes the results (tables and graphs) from the Results "
        "section.",
    "NotebookPage.preview": "What eLabFTW will receive.",
    "NotebookPage.b_copy": "Copies the entry with tables and colours – paste with Ctrl+V into "
        "eLabFTW.",
    "NotebookPage.b_send": "Creates or updates the eLabFTW experiment directly. Your own text "
        "in eLabFTW outside the DOMA part stays.",
    "text:Copy title": "Copies ID + title for eLabFTW's title field.",
    "text:Copy as Markdown": "The entry as Markdown, for Markdown editors.",
    "text:Save as HTML": "Saves the entry as a web page with the plate pictures.",
    "text:Copy plate picture": "Copies the plate as a picture.",
    # ---- protocol
    "ProtocolPage.table": "The steps of the experiment in time order. Click one to edit it.",
    "ProtocolPage.ed_title": "Name of the step.",
    "ProtocolPage.ed_when": "Date and time of the step.",
    "ProtocolPage.ed_wells": "Wells or samples this step applies to.",
    "ProtocolPage.ed_text": "Details (reagents, concentrations, times). Templates fill in "
        "typical text.",
    "text:Now": "Sets the time of the step to now.",
    "text:Duplicate": "Copies the step, e.g. for the next day.",
    "text:Delete step": "Removes the step.",
    "text:Edit templates": "Your protocol templates: name, default text and what is filled in "
        "from the experiment.",
    "text:Fill in from experiment": "Adds what this step takes from the entry (antibodies, "
        "conditions, wells, slides).",
    "text:Seed cells": "Adds a 'seed cells' step.",
    "text:Infection": "Adds an infection step.",
    "text:Transfection": "Adds a transfection step.",
    "text:Treatment": "Adds a treatment step with the conditions and wells of the plate.",
    "text:Medium change": "Adds a medium change.",
    "text:Fixation": "Adds a fixation step.",
    "text:Permeabilization": "Adds a permeabilization step.",
    "text:Blocking": "Adds a blocking step.",
    "text:Primary antibodies": "Adds the primary antibody step with the antibodies of the "
        "stainings.",
    "text:Secondary antibodies": "Adds the secondary antibody step.",
    "text:Nuclear stain": "Adds the nuclear stain with the dyes of the stainings.",
    "text:Mounting": "Adds mounting with slides and medium.",
    "text:Imaging": "Adds the imaging step (microscope, objective).",
    "text:Note": "Adds a free note.",
    "text:Common": "Frequent steps.",
    # ---- staining
    "StainingPage.lst": "The stainings of this entry (e.g. 'Tubulin + Actin'). Each can be "
        "assigned to wells on the plate.",
    "StainingPage.ed_name": "Name of the staining.",
    "StainingPage.b_color": "Colour of the staining on the plate.",
    "StainingPage.table": "Antibodies and dyes: target, host, dilution, fluorophore (gives the "
        "channel colour), lot.",
    "StainingPage.b_lib": "Takes a staining from your library.",
    "text:+ Staining": "New staining.",
    "text:+ Row": "Adds an antibody or dye.",
    "text:Remove row": "Removes the selected antibody / dye.",
    "text:Save to library": "Keeps this staining for later experiments.",
    "text:From library": "Takes a staining from the library.",
    "text:Assign to wells on the plate": "Plates page, staining layer: select wells and click "
        "the staining.",
    # ---- results
    "ResultsPage.lst": "Results added to this entry (counting, PLATO …).",
    "ResultsPage.ed_title": "Title of the result in the notebook entry.",
    "ResultsPage.ed_text": "Your text about this result.",
    "ResultsPage.ck_inc": "Includes this result in the notebook entry / eLabFTW.",
    "ResultsPage.table": "The summary table of the result.",
    "ResultsPage.b_qc": "Opens the QC report (PDF of all counted images).",
    "ResultsPage.b_view": "Browse the counted images with their objects (or open the PLATO "
        "project).",
    "text:Open folder": "Opens the folder with the files of this result.",
    "text:Remove": "Removes the selected item(s).",
    # ---- slides
    "SlidesPage.tabs": "Your slide boxes. + Box adds one.",
    "SlidesPage.view": "The box from above: every slot with its slide. Drag slides between slots; "
        "click to see its coverslips.",
    "SlidesPage.inbox": "Coverslips waiting to be mounted (made from wells).",
    "SlidesPage.b_mount": "Puts the selected coverslips on new slides (n per slide) and the "
        "slides into a box.",
    "SlidesPage.ed_find": "Finds slides and coverslips by sample, condition, staining or label.",
    "SlidesPage.ck_exp": "Dims slides of other experiments.",
    "SlidesPage.ed_label": "What is written on the slide.",
    "SlidesPage.ed_date": "Date the slide was mounted.",
    "SlidesPage.cb_medium": "Mounting medium.",
    "SlidesPage.cb_color": "Colour of the slide in the box view.",
    "SlidesPage.sp_cap": "Places for coverslips on this slide.",
    "SlidesPage.t_cs": "Coverslips on this slide with sample, condition and staining.",
    "SlidesPage.ed_cs_notes": "Note for this coverslip.",
    "SlidesPage.ed_notes": "Notes for this slide.",
    "text:+ Box": "New slide box.",
    "text:Box": "Name, location, size and colour of this box.",
    "text:From wells": "Plates page: select wells, then 'Coverslips from wells'.",
    "text:Mount": "Mounts the coverslips on slides.",
    "text:On selected slide": "Puts the selected coverslips on the selected slide.",
    "text:Unmount": "Takes the coverslip off the slide (back to 'To mount').",
    "text:Delete slide": "Deletes the slide; its coverslips go back to 'To mount'.",
    "text:Move to": "Moves the slide into another box or onto the bench.",
    "text:Copy info": "Copies slide and coverslips as text.",
    "text:New slide here": "New empty slide in this slot.",
    # ---- library
    "LibraryPage.stainings": "Stainings you reuse in every entry.",
    "LibraryPage.steps": "Protocol step templates.",
    "StepsEditor.t": "Protocol templates: name and default text. Edit in place.",
    "text:+ Step": "New template step.",
    "text:Up": "Moves the selected item up.",
    "text:Down": "Moves the selected item down.",
    # =====================================================================================
    # Dialogs
    # =====================================================================================
    "SamplesDialog.table": "Every image with sample, condition, well, plate and time. Edit "
        "cells like in Excel; several selected cells get the same value.",
    "SamplesDialog.ed_filter": "Shows only rows containing this text.",
    "text:Wells from position names": "Reads the well (A01, B3 …) from the position / series "
        "names of the files.",
    "text:Times from file names": "Reads the time point from the file name (24h, 48hpi, d3 …).",
    "text:Link to plate plan": "Takes sample and condition from a plate of the plate plan.",
    "LinkPlateDialog.cb_plate": "The plate of the plate plan the images come from.",
    "LinkPlateDialog.rb_names": "The well is in the position or file name (A01, B3 …) – the "
        "most reliable way.",
    "LinkPlateDialog.rb_order": "The images were acquired well by well in a known order: series "
        "1, 2, 3 … go to the planned wells in that order.",
    "LinkPlateDialog.cb_order": "The order in which the microscope visited the wells "
        "(row-wise, column-wise, meander …).",
    "LinkPlateDialog.ck_file": "Each file starts again at the first well (one file per plate "
        "region).",
    "ExportDialog.rb_cur": "Exports only the image shown now.",
    "ExportDialog.rb_sel": "Exports the images selected in the Explorer.",
    "ExportDialog.rb_all": "Exports every image of the project.",
    "ExportDialog.ck_skip": "Leaves out images you excluded (X).",
    "ExportDialog.cb_mode": "What is saved: maximum projection, one plane, or the whole "
        "Z-stack.",
    "ExportDialog.rb_zall": "Projection over all planes.",
    "ExportDialog.rb_zsub": "Projection over a range of planes.",
    "ExportDialog.sp_z0": "First plane.",
    "ExportDialog.sp_z1": "Last plane.",
    "ExportDialog.rb_pcur": "The plane shown now.",
    "ExportDialog.rb_pmid": "The middle plane of every stack.",
    "ExportDialog.rb_pnum": "This plane number for every image.",
    "ExportDialog.sp_pnum": "Plane number.",
    "ExportDialog.rb_whole": "The whole image.",
    "ExportDialog.rb_crop": "Only the crop.",
    "ExportDialog.ck_display": "Also stores DOMA's colours and display range in the TIFF, so "
        "Fiji opens it looking the same. Raw values are never changed.",
    "ExportDialog.cb_dest": "Where the TIFF files go.",
    "DeconDialog.rb[current]": "Deconvolves only the current image.",
    "DeconDialog.rb[selected]": "Deconvolves the images selected in the Explorer.",
    "DeconDialog.rb[all]": "Deconvolves all images with this number of channels.",
    "DeconDialog.cb_mod": "Microscope type – decides the PSF model (widefield, confocal, "
        "spinning disk).",
    "DeconDialog.sp_pin": "Pinhole diameter in Airy units (confocal).",
    "DeconDialog.sp_na": "Numerical aperture of the objective.",
    "DeconDialog.cb_imm": "Immersion medium (oil, water, glycerol, air).",
    "DeconDialog.sp_ni": "Refractive index of the immersion medium.",
    "DeconDialog.cb_smp": "Mounting medium of the sample.",
    "DeconDialog.sp_ns": "Refractive index of the sample; a mismatch to the immersion causes "
        "depth-dependent blur that the PSF then includes.",
    "DeconDialog.sp_depth": "Depth of the imaged region below the coverslip.",
    "DeconDialog.ck_meta": "Uses each file's own optics from its metadata (NA, wavelengths, "
        "pinhole) instead of the values above.",
    "DeconDialog.tbl": "Channels: deconvolve or not, emission wavelength and PSF.",
    "DeconDialog.cb_alg": "Richardson–Lucy (classic) or with total-variation regularisation "
        "(less noise amplification).",
    "DeconDialog.sp_it": "Iterations: more = sharper but noisier. 20–40 for confocal.",
    "DeconDialog.sp_lam": "Strength of the regularisation (only with TV).",
    "DeconDialog.cb_bg": "Background in the image model (camera offset).",
    "DeconDialog.sp_bg": "Fixed background value.",
    "DeconDialog.ed_out": "Folder for the deconvolved OME-TIFFs, PSFs and the report.",
    "DeconDialog.ck_add": "Adds the results to the project (next to the originals).",
    "DeconDialog.cb_pch": "Channel shown in the preview.",
    "DeconDialog.b_prev": "Tries the settings on a small region first – to choose iterations.",
    "DeconDialog.b_run": "Starts the deconvolution (runs in the background).",
    "LabelsDialog.edits": "Label of this channel; empty = the grey default.",
    "text:Clear all": "Removes all labels of this level.",
    "text:Fill in": "Copies the grey default labels into the fields to edit them.",
    "ReportDialog.ed_title": "Title of the report.",
    "ReportDialog.cb_which": "Which images: all, only labelled, or one category.",
    "ReportDialog.ck_excl": "Also shows excluded images.",
    "ReportDialog.cb_group": "Group the images by sample or by label.",
    "ReportDialog.cb_pan": "Panels per image: merge only, channels, or both.",
    "ReportDialog.cb_con": "Contrast in the report: as shown or auto.",
    "ReportDialog.ck_land": "Landscape pages.",
    "text:Create PDF": "Writes the report.",
    "SettingsDialog.ed_url": "Address of your eLabFTW (e.g. https://elab.example.org).",
    "SettingsDialog.ed_key": "Personal API key (eLabFTW: your name › Settings › API keys, "
        "Read/Write). Stored encrypted.",
    "SettingsDialog.ck_attach": "Uploads result files (QC report, Excel, CSV) as attachments.",
    "SettingsDialog.ck_verify": "Checks the server certificate (keep on unless your institute "
        "uses its own certificates).",
    "text:Test connection": "Checks address and key and shows who you are logged in as.",
    "text:Show": "Shows the key in plain text.",
    "TemplatesDialog.t": "Your protocol templates.",
    "BoxDialog.ed_name": "Name of the box.",
    "BoxDialog.ed_loc": "Where the box is (fridge, freezer, shelf).",
    "BoxDialog.cb_preset": "Typical box sizes.",
    "BoxDialog.sp_slots": "Number of slide slots.",
    "BoxDialog.sp_cols": "Slots per row in the picture.",
    "BoxDialog.b_color": "Colour of the box.",
    "BoxDialog.ed_notes": "Notes on the box.",
    "TableViewer.tree": "All result tables of the project and this session.",
    "TableViewer.ed_filter": "Shows only rows containing this text.",
    "TableViewer.cb_col": "Search in all columns or in one.",
    "TableViewer.b_excel": "Opens the file in Excel.",
    "TableViewer.b_folder": "Shows the file in the Explorer.",
    "text:Graph": "Dot / bar plot of one column per sample (and condition) with mean ± SD.",
    "text:Save as": "Saves the visible rows as CSV.",
    "TableGraphDialog.cb_y": "Column that is plotted.",
    "TableGraphDialog.cb_g": "Grouping (x axis), e.g. sample.",
    "TableGraphDialog.cb_g2": "Second grouping (colours), e.g. condition.",
    "TableGraphDialog.cb_kind": "Plot type: dots, bars, box plot.",
    "TableGraphDialog.cb_err": "Error bars: SD or SEM.",
    "AutoContrastDialog.preset_buttons[off]": "Classic percentiles (background stays grey).",
    "AutoContrastDialog.preset_buttons[low]": "Black = background level.",
    "AutoContrastDialog.preset_buttons[medium]": "Black = background + 1 × noise (default).",
    "AutoContrastDialog.preset_buttons[high]": "Black = background + 2 × noise.",
    "AutoContrastDialog.preset_buttons[max]": "Black = background + 3 × noise.",
    "AutoContrastDialog.cb_method": "How black is found: background + noise (robust for "
        "fluorescence) or plain percentiles.",
    "AutoContrastDialog.sl_k": "How far above the background the black point lies, in units "
        "of the background noise.",
    "AutoContrastDialog.sp_k": "Noise factor k: black = background + k × noise.",
    "AutoContrastDialog.sp_lo": "Share of the darkest pixels shown black.",
    "AutoContrastDialog.sp_sat": "Share of the brightest pixels shown white (saturated).",
    "AutoContrastDialog.sp_cap": "Safety limit: black never goes higher than this fraction of "
        "the range.",
    "text:Defaults": "Back to the default settings.",
    # ---- counting results / QC
    "CountResultsWindow.cb_meas": "What is plotted: survival, alive, dead, % alive, area …",
    "CountResultsWindow.cb_err": "Error bars over the wells: SD or SEM.",
    "CountResultsWindow.ck_ind": "Also draws every single well as a thin line.",
    "CountResultsWindow.cb_time": "Time point of the bar chart and heat map.",
    "CountResultsWindow.b_qc": "Every counted image with circles around its objects (green "
        "alive, red dead) – check the counting.",
    "CountResultsWindow.cb_entry": "The lab book entry the results go to.",
    "CountResultsWindow.b_lab": "Adds table, graph, CSVs and QC report to the lab book entry.",
    "text:QC report (PDF)": "All QC pictures on A4 pages.",
    "text:Copy graph": "Copies the graph as a picture.",
    "text:Save graph": "Saves the graph (PNG, PDF or SVG).",
    "text:Open in Tables": "Opens the result table in the table viewer.",
    "QCViewer.cb_grp": "Shows the images of one sample · condition.",
    "QCViewer.ck_low": "Shows only images where nothing was counted or an error occurred – "
        "the ones worth checking.",
    "QCViewer.lst": "All counted images; ← / → step through them.",
    "text:Open in Analyze": "Opens the full image in Analyze with the counting settings – to "
        "check or change the threshold.",
    "text:Open PDF report": "Opens the QC report.",
    # ---- batch analysis dialog (texts are generated, these are the common ones)
    "text:Run": "Starts the batch analysis.",
    "text:Skip images excluded from the figure classification": "Leaves out images you "
        "excluded.",
    "text:Save QC images of the contact sites (TIFF per image)": "Saves the masks and contact "
        "sites of every image as TIFF, to check the segmentation.",

    # ---- more Classify
    "action:cat2": "Gives the image category 3.", "action:cat3": "Gives the image category 4.",
    "action:cat4": "Gives the image category 5.", "action:cat5": "Gives the image category 6.",
    "action:cat6": "Gives the image category 7.", "action:cat7": "Gives the image category 8.",
    "action:cat8": "Gives the image category 9.",
    "action:cls_layout_auto": "Arranges the panels for the largest size in this window.",
    "action:cls_layout_row": "All panels in one row.",
    "action:cls_layout_2": "Panels in a grid with 2 columns (e.g. 2 × 2 for four channels).",
    "action:cls_layout_3": "Panels in a grid with 3 columns.",
    "action:cls_view_color": "Every channel in its colour on black.",
    "action:cls_view_gray": "Channels in grey (white signal on black) – fine structures are "
        "easier to judge; the merge stays in colour.",
    "action:cls_view_gray_inv": "Dark signal on white – like a printed figure.",
    "action:cls_view_color_inv": "The channel colour on white.",
    "ClassifyController.chan_rows[][show]": "Shows this channel as its own panel.",
    "ClassifyController.chan_rows[][color]": "Display colour of the channel here (follows the "
        "Figure mode until you change it).",
    "ClassifyController.chan_rows[][plane]": "This channel always shows the current Z plane, "
        "never the projection – for brightfield or DIC.",
    "ClassifyController.chan_rows[][slider]": "Display range of the channel: left = black, "
        "right = full colour.",
    # ---- start screen / empty project
    "text:Open Folder": "Adds a folder with images (ND2, LIF, CZI, TIFF) to the project.",
    "text:Open Files": "Adds single image files.",
    "text:Open Project": "Opens a saved project.",
    "text:Auto contrast": "Auto contrast for all channels (A).",
    "text:Export": "Starts the export.",
    # ---- group boxes of dialogs
    "text:Images": "Which images are used.",
    "text:What": "What is exported.",
    "text:Area": "Whole image or crop.",
    "text:Save to": "Where the files go.",
    "text:Microscope (point spread function)": "The optics of the microscope – they define the "
        "blur (PSF) that deconvolution removes. Take the values from the acquisition.",
    "text:Channels": "Which channels are processed and with which wavelength / PSF.",
    "text:Algorithm": "How the deconvolution runs.",
    "text:Output": "Where the results are written.",
    "SlidesPage.b_slot_mount": "Creates a slide in the selected empty slot.",
    "ProtocolPage.editor": "The selected protocol step.",
    "label:Every 'Add to results' adds rows here.": "Opens the results in the table viewer "
        "(sort, filter, statistics, graphs).",
    "label:ROIs": "Draw a region of interest.",
    # ---- generated texts (batch analysis dialog)
    "start:Colocalization (": "Calculates the colocalization of every image with the current "
        "settings.",
    "start:Intensity (": "Measures area, mean and integrated density in every image.",
    "start:Object counts (": "Counts and measures the objects of every image.",
    "start:Rim enrichment (": "Measures the rim enrichment of every object in every image.",
    "start:Contact sites (": "Measures the contact sites of every image.",
    "start:All images (": "Runs on every image of the project.",
    "start:Selected in the Explorer (": "Runs on the images selected in the Explorer.",
    "start:Skip images excluded": "Leaves out images you excluded (X).",
    "start:Current image": "Only the image shown now.",

    # ---- Z order
    "text:Z Order": "Which end of a Z-stack is plane 1. DOMA puts plane 1 at the glass (the "
        "cells above it), whatever way the stack was recorded.",
    "text:Plane 1 at the Glass (Automatic from the File)": "Reads from the file whether the "
        "stack was recorded from the bottom up or the top down (NIS-Elements direction or Z "
        "positions, LAS X step, OME positions) and reverses stacks recorded from the top, so "
        "plane 1 is always at the glass. Applies to every mode, the 3D view and exports.",
    "text:Upright Microscope (Glass Above the Cells)": "For upright microscopes: there the "
        "coverslip is above the cells, so the automatic rule works the other way round.",
    "text:Reverse Z Order of This File": "Turns the stack of this file upside down (e.g. when "
        "it was recorded the wrong way and the file cannot tell). Figure rows keep showing "
        "the same physical planes.",
    "text:Automatic for This File": "Forgets the manual setting of this file – the file's "
        "metadata decides again.",
    "start:Reverse Z order (": "Turns the Z-stacks of the selected files upside down.",
    "start:Z order as recorded (": "Shows the selected files in the order they were recorded.",
    "text:Z order automatic again": "Lets the files' metadata decide the Z order again.",

    # ---- objects in 2D and 3D
    "AnalyzeController.sp_obj_max": "Objects larger than this are ignored (pixels; voxels in a "
        "Z-stack) – e.g. clumps. 0 = no limit.",
    "AnalyzeController.ck_obj_edges": "Leaves out objects that touch the image border in X / Y: "
        "they are cut off, so their size and shape would be wrong (like 'exclude on edges' "
        "in Fiji).",
    "AnalyzeController.ck_obj_split": "Separates round objects that touch each other, using "
        "the distance map (in a Z-stack in 3D with the true voxel size). Set the typical "
        "object radius next to it.",
    "AnalyzeController.sp_obj_split": "Typical radius of one object. Two centres closer than "
        "this stay one object – increase it if single objects are cut in pieces.",
    "AnalyzeController.ck_obj_shape": "Adds shape measurements to every object. 2D: perimeter, "
        "circularity, fitted ellipse, aspect ratio, roundness, Feret diameters, solidity – "
        "identical to ImageJ's Analyze Particles. 3D: surface area, sphericity, equivalent "
        "ellipsoid, elongation, Feret diameter – identical to MorphoLibJ – and the largest "
        "inscribed sphere.",
    "text:Label TIFF": "Saves the objects map: every object has its number as pixel value "
        "(as the 3D Objects Counter's 'Objects map') – open it in Fiji to check or to measure "
        "further.",
    # ---- figure annotations
    "MainWindow.annot_buttons[arrow]": "Arrow: drag on a panel from the tail to the tip. It "
        "is drawn in every panel of the row at the same place (or as chosen on the right) and "
        "appears in the PDF, the layout preview and when copying.",
    "MainWindow.annot_buttons[head]": "Arrowhead – the classic marker of microscopy figures: drag "
        "towards the structure, the tip ends where you release. A single click places one "
        "pointing at the clicked spot.",
    "MainWindow.annot_buttons[line]": "Straight line: drag from start to end (e.g. to mark a "
        "border). Right-click it for a dashed line.",
    "MainWindow.annot_buttons[rect]": "Box: drag over the area to frame it – e.g. the region "
        "shown enlarged in another panel. Right-click for dashed.",
    "MainWindow.annot_buttons[ellipse]": "Ellipse / circle: drag over the area to circle a cell "
        "or a structure.",
    "MainWindow.annot_buttons[text]": "Text: click where it should be centred and type it – "
        "e.g. *, #, an arrow label or a letter. Double-click a text to change it.",
    "MainWindow.cb_annot_color": "Colour of new annotations. White and yellow stand out on dark "
        "fluorescence images; right-click an existing annotation to change its colour.",
    "MainWindow.cb_annot_size": "Size of new annotations (line width, arrowhead, text). Like the "
        "scale bar it is relative to the panel, so it looks the same in every panel size.",
    "MainWindow.cb_annot_on": "Where new annotations appear: on all panels of the row (same spot "
        "in every channel and the merge), only on the merge, or only on the panel you draw on.",
    "MainWindow.b_annot_del": "Deletes the selected annotation (also Del). Ctrl+Z brings it "
        "back.",
    "MainWindow.b_annot_clear": "Deletes all annotations of this image. Ctrl+Z brings them back.",
    "MainWindow.lbl_annot": "Annotations belong to the image, not to one panel: they are stored "
        "in image coordinates, so every panel of this image shows them at the same structure – "
        "whatever its crop. Right-click an annotation › 'Only in panels with this crop' limits "
        "it to the crop it was drawn in.",
    # ---- project library
    "action:project_library": "All your projects in one list, named by date and project name. "
        "DOMA keeps a copy of every project in its own folder on this computer (Windows: "
        "%LOCALAPPDATA%\\DOMA\\Projects – updates do not touch it), so you never have to search "
        "your drives. If the drive with the images is not connected, the list says so; the "
        "project still opens (figure list, labels, results, annotations, plate plan) and the "
        "images follow as soon as the drive is connected.",
    "LibraryDialog.b_open": "Opens the project. If its drive is not connected you can try again "
        "after connecting it, or open it without images. If Windows gave the drive another "
        "letter, DOMA offers to update the paths.",
    "LibraryDialog.b_rename": "Renames the project in the library. "
        "The image folder and the working project are not renamed.",
    "LibraryDialog.b_show": "Opens the folder with the images and the working project "
        "(its output folder) in the file manager.",
    "LibraryDialog.b_remove": "Takes the project out of the library – its copy goes to the "
        "'Removed' subfolder. The images and the working project next to them stay; opening "
        "the project again puts it back.",
    "LibraryDialog.b_refresh": "Checks again which drives are connected (e.g. after plugging in "
        "the SSD).",
    "LibraryDialog.table": "Status: ● images available, ○ drive not connected, ◐ drive "
        "connected with another letter (DOMA can update the paths), ◌ drive there but the "
        "image folder is missing (moved / renamed?). Double-click opens a project.",
    "LibraryDialog.ed_filter": "Shows only projects whose name, date, drive or status contain "
        "this text.",
    # ---- zoom panel
    "MainWindow.annot_buttons[zoom]": "Zoom panel: drag a square on a channel panel or the "
        "merge of the preview. That region is shown enlarged as an extra panel after the merge "
        "(with its own scale bar) and framed in the merge in the same colour – the usual "
        "'inset' of microscopy figures. A click moves an existing zoom to the clicked spot; "
        "without a tool you can drag the frame in the merge.",
    "MainWindow.ck_zoom": "Adds (or removes) the zoom panel of this image: an enlarged part of "
        "the merge as an extra panel at the end of the row, framed in the merge. Like the "
        "annotations it belongs to the image, so every panel of it in the figure gets it. "
        "Ctrl+Z undoes.",
    "MainWindow.sp_zoom": "Edge length of the zoom region in µm. The panel title shows the "
        "magnification relative to the crop (e.g. Zoom (4×)).",
    "MainWindow.cb_zoom_col": "Colour of the frame in the merge and around the zoom panel. "
        "White or yellow stand out on dark fluorescence images.",
    "MainWindow.cb_zoom_box": "Where the zoom region is framed: only in the merge, or in every "
        "channel panel as well.",
    # ---- typing Z planes and time points
    "MainWindow.sp_z": "Z plane to type: click, type the number, Enter. Exact where the slider "
        "is too coarse; a number above the last plane goes to the last one. The arrows and "
        "Up / Down step one plane.",
    "MainWindow.sp_t": "Time point to type: click, type the number, Enter (e.g. 37 of 120). "
        "A number above the last time point goes to the last one.",
    "AnalyzeView.sp_z": "Z plane to type: click, type the number, Enter. Every analysis of the "
        "current plane uses it.",
    "AnalyzeView.sp_t": "Time point to type: click, type the number, Enter. Every analysis uses "
        "the time point shown.",
    "ClassifyView.sp_z": "Z plane to type: click, type the number, Enter. The panels then show "
        "this plane instead of the maximum projection (M switches back).",
    "ClassifyView.sp_t": "Time point to type: click, type the number, Enter.",
    # ---- playback and section view
    "MainWindow.play_z": "Plays through the Z planes (like the time bar of Imaris). Click again "
        "to pause; right-click to choose the speed (frames per second).",
    "MainWindow.play_t": "Plays the time-lapse – every time point in turn, looping at the end. "
        "Click again to pause; right-click: speed.",
    "AnalyzeView.play_z": "Plays through the Z planes. Right-click: speed.",
    "AnalyzeView.play_t": "Plays the time-lapse (each time point is loaded and shown). "
        "Right-click: speed.",
    "ClassifyView.play_t": "Plays the time-lapse. Right-click: speed.",
    "action:sections": "Section view, as in Imaris: the XY plane with the two orthogonal slices "
        "XZ (below) and YZ (right) through a crosshair. Click or drag in any view to move the "
        "crosshair, mouse wheel = Z, Ctrl + wheel = zoom. Z is stretched to its real µm. "
        "Shows at once whether a signal lies at the same height – e.g. at a membrane or inside "
        "the cell. Copy puts the three views on the clipboard.",
    "action:about": "Version, components and the terms of use (no warranty; results must be "
        "checked by the user).",
}
