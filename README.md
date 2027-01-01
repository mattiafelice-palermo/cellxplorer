<h1 align="center"><img src="frontend/public/app-icon.png" width="36" alt=""> CellXplorer</h1>

<p align="center"><strong>Battery cycling analysis for Windows</strong><br>
Compare cells across instruments, inspect individual cycles and share an interactive report.</p>

<p align="center">
  <a href="https://github.com/mattiafelice-palermo/cellxplorer/releases/latest"><strong>Download for Windows</strong></a> ·
  <a href="#a-first-comparison">Quick start</a> ·
  <a href="#supported-files">Supported files</a> ·
  <a href="#run-from-source">Run from source</a>
</p>

[![CellXplorer Cycles view with nine cells in three groups. Mean discharge capacity falls fastest for the reference group over 100 cycles. Shaded bands show variation between replicates.](docs/showcase/replicate-comparison.png)](docs/showcase/replicate-comparison.png)

**Does the difference between formulations exceed the variation between cells?**
Here each line follows three cells through 100 cycles. The shaded bands show one standard deviation
around each group mean. Switch to individual traces to see whether a single cell is driving a trend.

*These screenshots show the real app built from `main`. All nine cells, their names and their
measurements are synthetic. The latest stable installer may have fewer features.*

## A first comparison

1. In **Cell Database**, choose **Load cells**. If a test restarted in a new file, link the files in
   order under the same physical cell. Check the active material mass before comparing values in mAh/g.
2. Select the cells tested under the same conditions and use **Replicate** to group them. Create a
   **New analysis** with the groups you want to compare.
3. In **Cycles**, choose discharge capacity or capacity retention. Show individual cells, group means
   or both. Choose a standard deviation, standard error, range or percentile band.
4. In **Time / capacity**, enter a cycle number to examine the curves behind a change in capacity.
   Save the plots together so you can return to the same cells, settings and cycle selection.

## Explore a cycling run

Select a screenshot to open it at full size.

| Find the relevant cells | Inspect the test protocol |
| --- | --- |
| [![Cell Database showing nine synthetic cells, their cycle counts, capacities and import status](docs/showcase/cell-database.png)](docs/showcase/cell-database.png) | [![The voltage and current of a synthetic cell on a common time axis over four cycles](docs/showcase/voltage-current.png)](docs/showcase/voltage-current.png) |
| Check which cells are ready and which files need updating. Organize cells in projects without duplicating the originals. | Stack current below voltage to match changes in the voltage trace to charge, discharge and rest steps. |
| **Compare the same cycle** | **Look for shifts in the peaks** |
| [![Charge and discharge voltage against specific capacity at cycle 80 for one cell from each group](docs/showcase/voltage-profiles.png)](docs/showcase/voltage-profiles.png) | [![Discharge differential capacity against voltage with three traces, a smoothing control and mass normalization](docs/showcase/differential-capacity.png)](docs/showcase/differential-capacity.png) |
| Overlay cycle 80 for one cell from each group. Read how much capacity each cell delivers across the voltage window. | Switch those cells to **dQ/dV** to compare peak positions. Choose the charge or discharge branch and adjust smoothing. |

For more detailed comparisons, isolate protocol **Steps**, examine **C-rate** and **Chargeability**,
or use suitable pulse data to estimate direct current internal resistance (**DCIR**).
**Recap** puts capacity, efficiency, fade and cycle counts side by side.

## Share a result

Export a figure as **PNG**, take the plotted values into a spreadsheet as **CSV**, or choose
**Portable report** to save selected plots in a single **HTML** file. A colleague can open it in
a browser, zoom into the curves and export CSV data without installing CellXplorer.

<details>
<summary><strong>See the standalone report and how to reopen an analysis</strong></summary>

[![Standalone HTML report showing a saved-plot list, interactive capacity curves, CSV export and a summary of the cells](docs/showcase/portable-report.png)](docs/showcase/portable-report.png)

A linked report identifies the source files by path and checksum. A self-contained report can
also carry the original files. Import the report into CellXplorer to recover the analysis,
its settings and the source references. Recomputing requires access to the matching source data.

**Before sharing**, check sample labels and file paths. Reports retain metadata and source
references even when you leave out the originals.
[Portable report format and import behavior](docs/portable-analysis-html.md)

</details>

## Supported files

| Instrument | Input | What you can analyze |
| --- | --- | --- |
| **Neware** | `.nda`, `.ndax`, structured Neware `.xlsx` | Cycling data and recorded time series. Neware binary files use the NewareNDA parser. |
| **BioLogic** | Supported GCPL, CP, OCV and MB `.mpr` layouts | GCPL cycling, CP and OCV voltage traces, and MB voltage against time or capacity. CP can yield complete cycles when charge and discharge can be paired. |
| **Maccor** | Cycling exports in `.txt`, `.csv` or structured `.xlsx`, and verified 4608 numbered channel files such as `.060` | Recorded curves and, when the data allow, complete cycles. The native reader supports verified 5 A and 50 A profiles, flat loops, recorded cycle advances, linked subroutines and restarts. |

A voltage trace can be useful even when a complete cycle cannot be reconstructed. Cycle summaries
need identifiable charge and discharge intervals with usable capacity data. Arbitrary Excel sheets,
BioLogic `.mpt` files and unverified MPR techniques are outside the supported formats.

<details>
<summary><strong>BioLogic gaps and Maccor mass normalization</strong></summary>

- The independent BioLogic reader excludes impedance operations from supported MB runs and
  preserves visible gaps. It omits capacity intervals that cannot be assigned to an ordinary
  operation at a boundary. OCV alone supplies no complete cycles.
- For Maccor files, an explicitly labeled active material mass takes priority. Otherwise
  CellXplorer interprets a positive `SCap` as grams and converts it to milligrams. Override mass
  during import or when editing the cell. Clearing the override restores the source value.

</details>

## How the library works

CellXplorer keeps a single-user library on your computer. Each physical **Cell** has one ordered
chain of source files. Projects, folders, replicate groups and analyses refer to those cells.
An analysis records its selection, settings and the versions of the data behind its plots.
CellXplorer flags changed, missing or outdated sources so you can choose when to relink or recompute.

The optional **AI connection** uses the Model Context Protocol (MCP) and starts switched off.
If you enable it, a connected client can read cell names, values and figures in its allowed scope.
Information it reads can go to the client’s AI provider. Review the scope and permissions in
**Settings → AI connection** before connecting a client.

<details>
<summary><strong>Windows editions, storage and backups</strong></summary>

| Edition | Update channel | Default library |
| --- | --- | --- |
| CellXplorer | Stable | `%USERPROFILE%\.cellxplorer` |
| CellXplorer Beta | Preview | `%USERPROFILE%\.cellxplorer-beta` |
| CellXplorer Alpha | Early builds | `%USERPROFILE%\.cellxplorer-alpha` |

Each edition installs and updates independently. Stable can offer a separate Beta installer
after confirmation. Beta can start empty or take a one-time snapshot of a verified Stable
library. Alpha can copy a verified Stable or Beta library, keep its current library or start
empty. Starting empty in Alpha requires a data-loss acknowledgement. Copies leave the source
library intact and do not synchronize afterward. Managed imports in a copied library use the
destination edition’s own `imports` directory.

Set `CELLXPLORER_DATA` to select a separate library for development or tests. Each library has a
versioned SQLite database (`cellxplorer.db`) and regenerable Parquet files under `cache/`, keyed
by source hash and parser and calculation versions. CellXplorer backs up existing databases
under `backups/` before migration. Newer, unknown or damaged databases open in read-only
compatibility mode.

</details>

## Run from source

For the [Windows installer](https://github.com/mattiafelice-palermo/cellxplorer/releases/latest),
download the `x64-setup.exe` asset. For development, install Python 3.12+ and Node.js with npm,
then run these commands from the repository root in PowerShell.

```powershell
python -m pip install -r backend\requirements.txt
.\scripts\start-webapp.cmd
```

The launcher installs missing frontend dependencies, starts FastAPI on `127.0.0.1:8642`
and opens Vite at `http://127.0.0.1:5173`. Press `Ctrl+C` to stop both processes.

<details>
<summary><strong>Manual build and Windows packaging</strong></summary>

To serve a production frontend build through FastAPI on the default local port, stop the
development launcher first. With the Python dependencies installed, run the following.

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
python run.py
```

Open `http://127.0.0.1:8642`. The development launcher sets up a per-run API token.
Running `python run.py` on its own does not set that token.

To package the Windows application, follow the
[build prerequisites](docs/local-development.md) and run `.\scripts\build-app.cmd`.
The NSIS installer appears in `src-tauri\target\release\bundle\nsis`.
To build a specific edition use one of these commands.

```powershell
.\scripts\build-app.ps1 -Channel stable
.\scripts\build-app.ps1 -Channel beta
.\scripts\build-app.ps1 -Channel alpha
```

</details>

### Code map

- [Models](backend/app/models.py) define cells, source chains, groups and analyses. The internal
  `Test` and `TestFile` rows preserve compatibility with earlier libraries.
- [Services](backend/app/services/) handle parsing, stitching, caching, calculation and plotting.
  [Parsing dispatch](backend/app/services/parsing.py) is the single entry point for NewareNDA.
- [FastAPI routes](backend/app/routers/) expose the local API. The [frontend](frontend/src/pages/)
  and [analysis editor](frontend/src/features/analyses/editor/) provide the interactive workspace.

[Domain model](spec.md) · [Development and troubleshooting](docs/local-development.md) ·
[Architecture notes](docs/agent-knowledge/README.md)
