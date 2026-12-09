"""Build scaling-report.docx, the Word version of scaling-report.tex (same text, table and figure).

Usage (needs python-docx): python make_docx.py ../results/fig5_report_summary.png scaling-report.docx
"""
import sys

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

FIG, OUT = sys.argv[1], sys.argv[2]
NB = " "   # narrow no-break space (number-unit, thousands)
FONT = "Arial"

doc = Document()
sec = doc.sections[0]
sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
sec.left_margin = sec.right_margin = Cm(2.0)
sec.top_margin = sec.bottom_margin = Cm(2.0)

normal = doc.styles["Normal"]
normal.font.name = FONT
normal.font.size = Pt(10.5)
normal.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
normal.paragraph_format.space_after = Pt(6)
normal.paragraph_format.line_spacing = 1.1


def para(parts, style=None, size=None, after=None, before=None, align=None, keep_next=False):
    """parts: list of (text, fmt) with fmt a string of b/i/c (bold, italic, code)."""
    p = doc.add_paragraph(style=style)
    for text, fmt in parts:
        r = p.add_run(text)
        r.bold = "b" in fmt or None
        r.italic = "i" in fmt or None
        if "c" in fmt:
            r.font.name = "Courier New"
        if size:
            r.font.size = Pt(size)
    pf = p.paragraph_format
    if after is not None:
        pf.space_after = Pt(after)
    if before is not None:
        pf.space_before = Pt(before)
    if align is not None:
        p.alignment = align
    pf.keep_with_next = keep_next
    return p


def border(cell, **sides):
    tcPr = cell._tc.get_or_add_tcPr()
    b = tcPr.find(qn("w:tcBorders"))
    if b is None:
        b = OxmlElement("w:tcBorders")
        tcPr.append(b)
    for side, sz in sides.items():
        e = OxmlElement(f"w:{side}")
        e.set(qn("w:val"), "single")
        e.set(qn("w:sz"), str(sz))
        e.set(qn("w:color"), "000000")
        b.append(e)


def no_table_borders(table):
    tblPr = table._tbl.tblPr
    b = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        e = OxmlElement(f"w:{side}")
        e.set(qn("w:val"), "nil")
        b.append(e)
    tblPr.append(b)


# ---- title
para([("Inference scaling of AI climate emulators (aimip-claima) on MareNostrum 5 ACC", "b")], size=15, after=2)
sub = para([("Strong and weak scaling, GPU utilisation and energy  ·  December 2026", "")], size=10, after=10)
for r in sub.runs:
    r.font.color.rgb = RGBColor(0x55, 0x55, 0x55)

# ---- set-up
para([
    ("Set-up. ", "b"),
    (f"MN5 ACC nodes (4 × NVIDIA H100 64{NB}GB, 2 × Intel Xeon Platinum 8460Y+, 512{NB}GB), 1–32 nodes (1–128 GPUs). "
     "Two emulators run through the aimip-claima command-line tool: ", ""),
    ("ACE2-ERA5", "b"),
    (" (deterministic, 6-hourly; one run = 1460 steps = 1 simulated year) and ", ""),
    ("ArchesWeatherGen", "b"),
    (" (generative, daily; one run = 30 steps = 30 simulated days). One process per GPU, launched with ", ""),
    ("srun", "c"),
    ("; each process runs its share of independent runs one after another. The parallelism is therefore over "
     "independent simulations (ensemble members, start dates, years), the way AIMIP experiments are produced; "
     "a single simulation is not split across GPUs.", ""),
])
para([
    ("Strong scaling", "i"), (": a fixed set of 32 runs on 1–32 GPUs. ", ""),
    ("Weak scaling", "i"), (": 2 runs per GPU on 1–128 GPUs. Times are the wall time of the whole ", ""),
    ("srun", "c"),
    (" step, including model loading, input checks and output writing. GPU utilisation, memory and board power were "
     "sampled once per second with ", ""),
    ("nvidia-smi", "c"),
    ("; energy is GPU board energy only (Slurm energy accounting is not available on MN5 ACC). "
     f"All 28 jobs and all 1{NB}404 runs completed successfully.", ""),
], after=10)

# ---- table
para([("Table 1. Summary of the scaling results.", "b")], size=9.5, after=3, keep_next=True)
head1 = ["", "Strong scaling (1 → 32 GPUs)", "", "Weak scaling (1 → 128 GPUs)", "", "GPU busy while", "GPU memory",
         "GPU energy per"]
head2 = ["Model", "speed-up", "efficiency", "efficiency", "SYPD at 128 GPUs", "computing", "per run", "simulated year"]
rows = [
    ["ACE2-ERA5", f"21.7× / 32", f"68{NB}%", f"86–101{NB}%", f"54{NB}136", f"90–96{NB}%", f"6.2{NB}GiB", f"0.014{NB}kWh"],
    ["ArchesWeatherGen", f"16.8× / 32", f"53{NB}%", f"81–97{NB}%", f"5{NB}255", f"99{NB}%", f"5.4{NB}GiB", f"0.16{NB}kWh"],
]
widths = [Cm(3.3), Cm(1.8), Cm(1.8), Cm(1.8), Cm(2.0), Cm(2.1), Cm(1.8), Cm(2.4)]   # 17.0 cm
t = doc.add_table(rows=4, cols=8)
t.alignment = WD_TABLE_ALIGNMENT.CENTER
t.autofit = False
no_table_borders(t)
for row in t.rows:
    for j, c in enumerate(row.cells):
        c.width = widths[j]
for gc, w in zip(t._tbl.tblGrid.gridCol_lst, widths):   # the grid is what LibreOffice and Google Docs use
    gc.w = w
layout = OxmlElement("w:tblLayout")
layout.set(qn("w:type"), "fixed")
t._tbl.tblPr.append(layout)
t.cell(0, 1).merge(t.cell(0, 2))
t.cell(0, 3).merge(t.cell(0, 4))


def put(cell, text, bold=False, align=WD_ALIGN_PARAGRAPH.RIGHT):
    cell.text = ""
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(1)
    p.paragraph_format.space_before = Pt(1)
    p.alignment = align
    r = p.add_run(text)
    r.font.size = Pt(8.5)
    r.bold = bold or None


for j, h in enumerate(head1):
    if j in (2, 4):
        continue
    put(t.cell(0, j), h, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER if j in (1, 3) else WD_ALIGN_PARAGRAPH.RIGHT)
for j, h in enumerate(head2):
    put(t.cell(1, j), h, bold=True, align=WD_ALIGN_PARAGRAPH.LEFT if j == 0 else WD_ALIGN_PARAGRAPH.RIGHT)
for i, row in enumerate(rows):
    for j, v in enumerate(row):
        put(t.cell(2 + i, j), v, align=WD_ALIGN_PARAGRAPH.LEFT if j == 0 else WD_ALIGN_PARAGRAPH.RIGHT)
# booktabs-style rules: top, under the group headers (columns 1-4), mid, bottom
for j in range(8):
    border(t.cell(0, j), top=12)
    border(t.cell(1, j), bottom=6)
    border(t.cell(3, j), bottom=12)
for j in (1, 3):
    border(t.cell(0, j), bottom=4)
para([("SYPD: simulated years per wall-clock day, whole job. Speed-up relative to 1 GPU; ideal at 32 GPUs = 32. "
       f"Weak-scaling efficiency at 128 GPUs: 98{NB}% and 81{NB}%.", "")], size=8.5, before=3, after=10)

# ---- figure
fp = doc.add_paragraph()
fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
fp.paragraph_format.keep_with_next = True
fp.paragraph_format.space_after = Pt(2)
fp.add_run().add_picture(FIG, width=Cm(17.0))
para([
    ("Figure 1. ", "b"),
    ("a, b", "b"), (": strong scaling, a fixed workload of 32 runs on 1–32 GPUs, relative to 1 GPU. ", ""),
    ("d, e", "b"),
    (": weak scaling, 2 runs per GPU on 1–128 GPUs (32 nodes; dashed in e: ideal). The ACE2-ERA5 point at 4 GPUs in d "
     f"(121{NB}%) ran on a node whose file cache already held the model's input files. ", ""),
    ("c", "b"), (": GPU utilisation while the model computes. ", ""),
    ("f", "b"), (": GPU board energy per simulated year. Panels c and f use the weak-scaling jobs.", ""),
], size=9, after=12)

# ---- findings
para([("Findings", "b")], size=12, after=4, keep_next=True)
findings = [
    ("Near-ideal weak scaling. ",
     f"Adding GPUs adds throughput almost one-for-one: ACE2-ERA5 goes from 430 to 54{NB}136 SYPD on 1 to 128 GPUs "
     f"(32 nodes), ArchesWeatherGen from 51 to 5{NB}255 SYPD. The model computation per run is the same at every scale "
     f"(ACE2-ERA5 about 93{NB}s, ArchesWeatherGen about 83{NB}s), so runs on different GPUs and nodes do not slow each "
     f"other down. The lower points (ACE2-ERA5 86{NB}% at 64 GPUs, ArchesWeatherGen 81{NB}% at 128) come from longer "
     "start-up while up to 256 runs read their inputs from the parallel file system at the same time."),
    ("The GPUs are used efficiently. ",
     f"While the model computes, the GPU is 90–96{NB}% busy for ACE2-ERA5 and 99{NB}% for ArchesWeatherGen, and the "
     "GPU energy per simulated year does not grow with scale."),
    ("Strong-scaling loss comes from start-up, not from the model. ",
     f"Each run starts by loading the model and checking its input files (19{NB}GB of forcing data for ACE2-ERA5). "
     f"The first run on a node reads them from the parallel file system (ACE2-ERA5: 217{NB}s per run, against "
     f"166{NB}s for later runs; ArchesWeatherGen: 176{NB}s against 99{NB}s). With a fixed 32 runs, each GPU does fewer "
     "runs as GPUs are added, so this one-off cost weighs more; at 32 GPUs every GPU does a single run. Longer runs "
     "per GPU (the normal case for multi-decade AIMIP experiments) bring strong scaling towards the weak-scaling "
     "efficiency. Checking the input files once per node instead of once per run would remove most of the remaining "
     "loss."),
]
for head, body in findings:
    para([(head, "b"), (body, "")], style="List Bullet", after=4)

cp = doc.core_properties
cp.title = "Inference scaling of AI climate emulators (aimip-claima) on MareNostrum 5 ACC"
cp.author = ""
cp.last_modified_by = ""
cp.comments = ""
doc.save(OUT)
print("wrote", OUT)
