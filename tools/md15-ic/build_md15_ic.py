"""Build an md-1.5 initial state: the ERA5 monthly mean of one month on the 1.5 deg (121 x 240) grid.

35 channels come from the WeatherBench2 6-hourly ERA5 store, already conservatively regridded to 1.5 deg
(the model authors regridded with xESMF conservative_normed). Skin temperature (not in that store) and 2 m
dewpoint (all missing there) come from ERA5 0.25 deg files (esarchive daily ts, monthly tdps) and are regridded
here with conservative weights.

Usage: python build_md15_ic.py YYYY-MM TS_DAILY_NC TDPS_MONTHLY_NC OUT_NC
"""
import sys

import numpy as np
import pandas as pd
import xarray as xr

WB2 = "gs://weatherbench2/datasets/era5/1959-2023_01_10-6h-240x121_equiangular_with_poles_conservative.zarr"
LEVELS = [1000, 850, 700, 500, 250, 100, 50]

month, ts_path, tdps_path, out_path = sys.argv[1:5]
t0 = pd.Timestamp(f"{month}-01")
t1 = t0 + pd.offsets.MonthBegin(1)

ds = xr.open_zarr(WB2, storage_options={"token": "anon"}, consolidated=True)
assert ds.sizes["latitude"] == 121 and ds.sizes["longitude"] == 240
state_t = slice(t0, t1 - pd.Timedelta(hours=6))                 # 00, 06, 12, 18 UTC of every day
prec_t = slice(t0 + pd.Timedelta(hours=6), t1)                  # 6-h totals ending inside the month
n_state = ds.time.sel(time=state_t).size
n_prec = ds.time.sel(time=prec_t).size
print(f"{month}: {n_state} state times, {n_prec} precipitation times")


def mean(name, sel=None, t=state_t):
    da = ds[name].sel(time=t)
    if sel:
        da = da.sel(**sel)
    return da.mean("time").load()


def latlon(da):  # WB2 stores (..., longitude, latitude); write (..., lat, lon) with lat ascending
    da = da.rename(latitude="lat", longitude="lon")
    return da.transpose(*[d for d in da.dims if d not in ("lat", "lon")], "lat", "lon").sortby("lat")


out = {
    "sp": mean("surface_pressure"),
    "t2m": mean("2m_temperature"),
    "u10": mean("10m_u_component_of_wind"),
    "v10": mean("10m_v_component_of_wind"),
    "msl": mean("mean_sea_level_pressure"),
    "z500": mean("geopotential", {"level": 500}),
    # m of water per 6 h -> kg m-2 s-1
    "mtpr": mean("total_precipitation_6hr", t=prec_t) * 1000.0 / 21600.0,
}
units = {"sp": "Pa", "t2m": "K", "d2m": "K", "u10": "m s-1", "v10": "m s-1", "msl": "Pa", "z500": "m2 s-2",
         "mtpr": "kg m-2 s-1", "skt": "K", "t": "K", "q": "kg kg-1", "u": "m s-1", "v": "m s-1"}
pl = {k: mean(n, {"level": LEVELS}) for k, n in
      (("t", "temperature"), ("q", "specific_humidity"), ("u", "u_component_of_wind"), ("v", "v_component_of_wind"))}

tlat = np.linspace(-90, 90, 121)
tlon = np.arange(240) * 1.5


def esarchive_month_1p5(path, var, min_steps):
    """Monthly mean of an esarchive 0.25 deg field, 0.25 -> 1.5 deg conservative (cells centred on the 1.5 deg
    points, half-width 0.75 deg: 7 source points per direction, the two edge points weighted 1/2, latitude
    weights times cos(lat); polar cells are clipped at the pole)."""
    da = xr.open_dataset(path)[var]
    assert da.sizes["lat"] == 721 and da.sizes["lon"] == 1440
    sel_t = da.time.dt.strftime("%Y-%m").values == month
    assert sel_t.sum() >= min_steps, f"{path}: only {sel_t.sum()} steps in {month}"
    src = da.isel(time=sel_t).mean("time").sortby("lat")
    slat, slon, f = src.lat.values.astype(float), src.lon.values.astype(float), src.values.astype(float)
    assert np.allclose(slat[::6], tlat) and np.allclose(slon[::6], tlon) and np.isfinite(f).all()
    edge = np.array([0.5, 1, 1, 1, 1, 1, 0.5])
    off = np.arange(-3, 4)
    fl = np.zeros((721, 240))
    for j, lo in enumerate(tlon):  # longitude (periodic)
        idx = (int(round(lo / 0.25)) + off) % 1440
        fl[:, j] = (f[:, idx] * edge).sum(1) / edge.sum()
    res = np.zeros((121, 240))
    for i, la in enumerate(tlat):  # latitude
        idx = int(round((la + 90) / 0.25)) + off
        ok = (idx >= 0) & (idx <= 720)
        w = edge[ok] * np.cos(np.deg2rad(slat[idx[ok]]))
        res[i] = (fl[idx[ok]] * w[:, None]).sum(0) / w.sum()
    return res, da.attrs.get("units")


skt, skt_u = esarchive_month_1p5(ts_path, "ts", 28)
d2m, d2m_u = esarchive_month_1p5(tdps_path, "tdps", 1)
assert skt_u == "K" and d2m_u == "K", (skt_u, d2m_u)

coords = {"lat": ("lat", tlat), "lon": ("lon", tlon)}
dsout = xr.Dataset(coords=coords)
for k, da in out.items():
    da = latlon(da)
    dsout[k] = (("time", "lat", "lon"), da.values[None].astype("float32"))
dsout["skt"] = (("time", "lat", "lon"), skt[None].astype("float32"))
dsout["d2m"] = (("time", "lat", "lon"), d2m[None].astype("float32"))
dsout = dsout.assign_coords(level=("level", np.array(LEVELS, dtype="int32")))
for k, da in pl.items():
    da = latlon(da).sel(level=LEVELS)
    dsout[k] = (("time", "level", "lat", "lon"), da.values[None].astype("float32"))
dsout = dsout.assign_coords(time=("time", [np.datetime64(t0.to_datetime64(), "ns")]))
for k in dsout.data_vars:
    dsout[k].attrs["units"] = units[k]
    assert np.isfinite(dsout[k].values).all(), k
dsout["lat"].attrs.update(units="degrees_north", standard_name="latitude")
dsout["lon"].attrs.update(units="degrees_east", standard_name="longitude")
dsout["level"].attrs.update(units="hPa", long_name="pressure level")
dsout.attrs.update(
    title=f"md-1.5 initial state: ERA5 monthly mean {month} on the 1.5 deg grid",
    source=f"WeatherBench2 {WB2} (6-hourly, conservative 1.5 deg; {n_state} times, precipitation "
           f"{n_prec} 6-h totals); skin temperature and 2 m dewpoint from ERA5 0.25 deg daily/monthly means "
           f"({ts_path}, {tdps_path}), regridded conservatively",
)
enc = {"time": {"units": f"days since {t0:%Y-%m-%d}", "calendar": "proleptic_gregorian", "dtype": "float64"}}
dsout.to_netcdf(out_path, encoding=enc)
print("wrote", out_path)
for k in dsout.data_vars:
    v = dsout[k].values
    print(f"  {k:5s} {str(v.shape):20s} min {v.min():.4g}  mean {v.mean():.4g}  max {v.max():.4g}")
