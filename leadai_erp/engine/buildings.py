"""Factory size estimate from free building outlines (Overture Maps buildings).

The roof area of the building a company sits in is a rough guide to its size. It is only an
estimate: a shop in a big complex is not a big company, so buildings with several businesses
inside are skipped. The city download is slow the first time (several minutes) and kept for
six months, because buildings change slowly.
"""
import math, os, threading, time

import duckdb

from .places import CACHE, _latest_release, slug

MAX_AGE = 180 * 86400
_lock = threading.Lock()
SIZES = [(150, "Very small"), (1000, "Small"), (5000, "Medium"), (math.inf, "Large")]


def city_file(state, city, g):
    f = CACHE / f"{slug(state, city)}.buildings.parquet"
    with _lock:
        if f.exists() and time.time() - f.stat().st_mtime < MAX_AGE:
            return f
        tmp = f.with_suffix(f".{os.getpid()}.tmp")
        try:
            c = duckdb.connect()
            c.execute("SET memory_limit='1GB'; SET threads=4; INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2'")
            c.execute(f"""COPY (
                SELECT bbox.xmin AS x0, bbox.ymin AS y0, bbox.xmax AS x1, bbox.ymax AS y1
                FROM read_parquet('s3://overturemaps-us-west-2/release/{_latest_release()}/theme=buildings/type=building/*')
                WHERE bbox.xmin < {g['e']} AND bbox.xmax > {g['w']} AND bbox.ymin < {g['n']} AND bbox.ymax > {g['s']}
            ) TO '{tmp.as_posix()}' (FORMAT parquet)""")
            c.close()
            tmp.replace(f)
        except Exception:
            tmp.unlink(missing_ok=True)
            if not f.exists():
                raise
    return f


def label(m2):
    return next(name for limit, name in SIZES if m2 < limit)


def measure(items, state, city, g, places_file):
    """Set c["building_m2"] and c["size_estimate"] on companies that sit in a building of their own."""
    pts = [(i, c["lat"], c["lon"]) for i, c in enumerate(items) if c.get("lat") is not None]
    if not pts:
        return
    f = city_file(state, city, g)
    pad = 0.00015  # about 15 m: map pins are often on the road in front of the gate
    con = duckdb.connect()
    con.execute("CREATE TEMP TABLE p(i INTEGER, lat DOUBLE, lon DOUBLE)")
    con.executemany("INSERT INTO p VALUES (?,?,?)", pts)
    rows = con.execute(f"""
        WITH b AS (SELECT * FROM read_parquet(?) WHERE x1 - x0 < 0.01 AND y1 - y0 < 0.01),
        hit AS (
            SELECT p.i, b.x0, b.y0, b.x1, b.y1,
                   (b.x1 - b.x0) * 111320 * cos(radians(p.lat)) * (b.y1 - b.y0) * 110574 AS m2,
                   row_number() OVER (PARTITION BY p.i ORDER BY (b.x1 - b.x0) * (b.y1 - b.y0) DESC) AS rk
            FROM p JOIN b ON p.lon BETWEEN b.x0 - {pad} AND b.x1 + {pad} AND p.lat BETWEEN b.y0 - {pad} AND b.y1 + {pad})
        SELECT i, x0, y0, x1, y1, m2 FROM hit WHERE rk = 1""", [f.as_posix()]).fetchall()
    # How many listed businesses share each building: a complex of shops says nothing about size.
    con.execute("CREATE TEMP TABLE h(i INTEGER, x0 DOUBLE, y0 DOUBLE, x1 DOUBLE, y1 DOUBLE, m2 DOUBLE)")
    con.executemany("INSERT INTO h VALUES (?,?,?,?,?,?)", rows)
    shared = dict(con.execute("""SELECT h.i, count(*) FROM h JOIN read_parquet(?) q
                                 ON q.lon BETWEEN h.x0 AND h.x1 AND q.lat BETWEEN h.y0 AND h.y1 GROUP BY h.i""",
                              [places_file.as_posix()]).fetchall())
    con.close()
    for i, x0, y0, x1, y1, m2 in rows:
        c = items[i]
        if shared.get(i, 0) > 3 or m2 < 60:  # under 60 m² is usually a gate cabin or shed next to the pin
            c["building_m2"], c["size_estimate"] = None, "Shared building" if shared.get(i, 0) > 3 else None
            continue
        m2 = int(round(m2 * 0.8, -1))  # outlines are boxed, so the box overstates the roof a little
        c["building_m2"], c["size_estimate"] = m2, label(m2)
