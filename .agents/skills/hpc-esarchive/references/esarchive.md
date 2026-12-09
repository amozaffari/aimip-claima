# esarchive reference

Run the commands below on the transfer node: `mn5 transfer 'COMMAND'` (read-only filter: no rm, cp, mv, git, uv, pip, redirects; copies go through `mn5 archive`, see `mn5 archive help`).

## What transfer2 is (checked 2026-10-07)

- No internet (downloads must happen elsewhere: MN5ACC4 or the Mac).
- No CPU-time limit (`ulimit -t unlimited`, unlike the 300 s limit on the login nodes), 48 cores,
  250 GB RAM. Sees `/gpfs/scratch/bsc32/...` and `/gpfs/scratch/ehpc819/...`, so it can read the
  archive and write straight to our scratch areas.
- A Python with xarray works there (same RHEL 9.6); aimip-claima has no MN5 env yet, so use earth2's venv:
  `/gpfs/projects/bsc32/$USER/git/earth2/.venv/bin/python`. Note: `mn5 transfer` refuses any command containing `/git/` (its read-only filter), so this path cannot be run through `mn5`; inspect files in a batch job or ask the user.
- BSC's batch copy tools are on PATH: `dtcp`, `dtrsync` (for large copies, submitted as transfer
  jobs; prefer them over plain `cp` for TB-scale moves).

## Archive layout

Top level is by data kind, then centre / product:

```
esarchive/
  recon/<centre>/<product>/        reanalyses, e.g. recon/ecmwf/era5, era5land, era5_oper, era5eda
  exp/ ...                          model experiments
  obs/ ...                          observations
```

Within a product (ERA5 as the example) data are grouped by **time resolution**, then one directory
per **variable (and level)**, then **one NetCDF file per month**:

```
recon/ecmwf/era5/
  1hourly/<var><level>-r1440x721cds/<var><level>_<YYYYMM>.nc   e.g. 1hourly/g500-r1440x721cds/g500_202001.nc
  6hourly/<var><level>-r1440x721cds/...                      e.g. 6hourly/hus500-r1440x721cds/hus500_202001.nc
  daily_mean/, monthly_mean/, constant/, docs/, README files
```

- `r1440x721` = the regular 0.25° grid (721 latitudes incl. both poles, 1440 longitudes): the same
  grid Earth2Studio models use. `cds` = downloaded from the Copernicus Climate Data Store.
- Variable names follow CMOR-style short names, not ERA5 short names: `tas` (2 m temperature),
  `psl` (mean sea level pressure), `ps` (surface pressure), `uas`/`vas` (10 m wind), `tdps`
  (2 m dewpoint), `ts` (skin temperature), `prw` (total column water vapour), `clwvi` (total
  column condensed water), `ta`/`ua`/`va`/`hus`/`hur` (pressure-level temperature, wind, specific
  and relative humidity), `g` (geopotential, m² s⁻²), `w` (vertical velocity, Pa s⁻¹),
  `swvl1..4` (soil moisture layers).
- **Coverage differs per variable**: always check the first and last file of each directory you
  plan to use (`ls <dir> | head -1; ls <dir> | tail -1`) rather than assuming a common end date.
- Directories can contain job logs (`dtcp_*.out`, `*.err`) and old copies (`*_old`); ignore them.
- Read `README.txt` / `docs/known_issues.txt` in a product directory before relying on it.

## How to search

Prefer `ls` with `grep` over `find` on the archive (it is large and slow to walk):

```bash
# products under a centre
ls -d /gpfs/archive/bsc32/esarchive/recon/ecmwf/*/
# variables at one time resolution, with level counts
ls /gpfs/archive/bsc32/esarchive/recon/ecmwf/era5/1hourly | sed -E "s/[0-9]+-r1440x721cds//" | sort | uniq -c
# levels available for one variable
ls /gpfs/archive/bsc32/esarchive/recon/ecmwf/era5/1hourly | grep -E "^ta[0-9]+-" | sed -E "s/ta([0-9]+)-.*/\1/" | sort -n
# coverage and size of one variable
d=/gpfs/archive/bsc32/esarchive/recon/ecmwf/era5/1hourly/tas-r1440x721cds; ls $d | head -1; ls $d | tail -1; ls $d | wc -l; du -sh $d
# inspect a file's variables, dims and time axis
/gpfs/projects/bsc32/$USER/git/earth2/.venv/bin/python -c "import xarray as xr; print(xr.open_dataset('<file>'))"
```

If `find` is unavoidable, bound it: `timeout 120 find <dir> -maxdepth 3 -iname "*<name>*"`.

## Copying data out: dtcp jobs only

**Transfer nodes are for data movement only: no computation on them** (no Python processing,
no format conversion, no long-running scripts). Listing, `du`/`stat` for sizes and submitting
copy jobs is fine. Anything that processes the data runs afterwards in a normal MN5 batch job on
the copy.

Always **measure the size before copying** and report it to the user, with the destination and
the free space there (`bsc_quota`; ehpc819 scratch ~35 TB free, bsc32 group scratch ~97% full,
ehpc819 projects only 1 TB). Copy only the months/levels needed, never a whole esarchive variable
directory (they go back to 1940 and are TB-scale).

```bash
# size of a selection (no copy)
ls /gpfs/archive/bsc32/esarchive/recon/ecmwf/era5/1hourly/tas-r1440x721cds/tas_2023*.nc | xargs stat -c %s | awk '{s+=$1} END {print s/1e9 " GB"}'
```

`dtcp` = `cp` submitted as a job on the transfer cluster (`archive` partition, default limit 18 h):

```bash
dtcp [--blocking] [--time=HH:MM:SS] <cp options> SOURCE... DEST
dtcp -n -t /dest/dir file1.nc file2.nc ...   # many files into one dir; -n = never overwrite
dtq                       # list your transfer jobs (squeue-like)
dtcancel <jobid>          # cancel one
```

- `dtcp` writes `dtcp_<jobid>.out` (one `'src' -> 'dest'` line per file) and `.err` into the
  **current directory**: `cd` to a logs folder first.
- The destination directory must exist (`mkdir -p` it first).
- With `-n`, resubmitting the same command only copies files still missing.
- Related tools in `/gpfs/apps/TRANSFER/DT/bin/`: `dtrsync`, `dtmv`, `dtrm`, `dtmkdir`, `dttar`,
  `dtchecksum`.
- **Tape (HSM).** `/gpfs/archive` moves old files to tape. Such files still list with their full
  size and readable permissions, but reading them fails with `cp: error reading ...: Permission
  denied`, leaving a partial copy. Check before copying:
  `/gpfs/apps/TRANSFER/DT/bin/hsmFileState <file>` prints `migrated` (on tape) or `resident`.
  In October 2026, 1,688 of 2,578 ERA5 monthly files needed for the EWB pilot were migrated; our
  account could not recall them (files owned by another user, group `earth`), so a recall has to
  be requested from BSC support / the esarchive maintainers. Count migrated files in a selection
  before submitting copies and tell the user.
- When building a file list in a shell chain, a final failing `ls` (month not in the archive)
  makes `$(...)` return non-zero and stops an `&&` chain: append `; true` inside the substitution.

In the earth2 repo (not this one) the ERA5 copy is scripted: `scripts/transfer/copy_esarchive_era5.sh
<months file> [--dry-run]` (run on transfer2 from the repo) submits one `dtcp` job per variable
directory into `/gpfs/scratch/ehpc819/$USER/earth2_ewb/esarchive/era5/`, mirroring the
archive layout; `--dry-run` prints the per-directory plan and total size without submitting.

