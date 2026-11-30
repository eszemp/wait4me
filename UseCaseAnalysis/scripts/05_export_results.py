"""Step 05: export results.

Files written to data/output/
  station_metrics.gpkg            layer station_metrics (EPSG:2056), one point per cluster and
                                  match_mode, all station-level metrics
  station_metrics_hourly.parquet  per cluster, match_mode, local hour
  service_metrics.parquet         per cluster, match_mode, incoming line
  transfer_pairs.parquet          every transfer pair with all metrics

Optional (--postgis): writes new tables uca_station_metrics (with point geometry in
EPSG:4326), uca_station_metrics_hourly and uca_service_metrics into the database given in
UseCaseAnalysis/.env (DB_NAME, DB_USER, DB_PASSWORD, DB_HOST, DB_PORT). The existing
station_buffers table is not touched. --postgis-pairs also uploads all transfer pairs
(large: tens of millions of rows for Switzerland).

Usage
  python 05_export_results.py
  python 05_export_results.py --postgis
"""
import argparse
import io
import os

import geopandas as gpd
from dotenv import load_dotenv

import config
from lib.db import connect

OUTPUT_DIR = config.DATA_DIR / "output"


def export_files(con):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    stations = con.execute(
        """
        SELECT s.*, c.x_lv95, c.y_lv95, c.stop_numbers::VARCHAR AS stop_numbers
        FROM station_metrics s JOIN clusters c USING (cluster_id)
        ORDER BY s.cluster_name, s.match_mode
        """
    ).df()
    gdf = gpd.GeoDataFrame(
        stations.drop(columns=["x_lv95", "y_lv95"]),
        geometry=gpd.points_from_xy(stations["x_lv95"], stations["y_lv95"]),
        crs="EPSG:2056",
    )
    gpkg = OUTPUT_DIR / "station_metrics.gpkg"
    gdf.to_file(gpkg, layer="station_metrics", driver="GPKG")
    print(f"{len(gdf)} rows -> {gpkg}")

    for table in ["station_metrics_hourly", "service_metrics"]:
        path = OUTPUT_DIR / f"{table}.parquet"
        con.execute(f"COPY {table} TO '{path.as_posix()}' (FORMAT parquet, COMPRESSION zstd)")
        print(f"{table} -> {path}")

    path = OUTPUT_DIR / "transfer_pairs.parquet"
    con.execute(
        f"COPY (SELECT * FROM transfer_pairs_enriched ORDER BY pair_id) "
        f"TO '{path.as_posix()}' (FORMAT parquet, COMPRESSION zstd)"
    )
    print(f"transfer_pairs -> {path}")
    return gdf


# --------------------------------------------------------------------------------------
# PostGIS
# --------------------------------------------------------------------------------------
PG_TYPES = {
    "int": "BIGINT", "float": "DOUBLE PRECISION", "bool": "BOOLEAN",
    "datetime": "TIMESTAMPTZ", "object": "TEXT", "string": "TEXT",
}


def pg_type(dtype):
    name = str(dtype)
    for key, value in PG_TYPES.items():
        if key in name.lower():
            return value
    return "TEXT"


def upload_dataframe(cur, df, table, geometry_wkt_column=None, srid=4326):
    """(Re)create ``table`` and COPY ``df`` into it."""
    columns = [c for c in df.columns if c != geometry_wkt_column]
    column_defs = [f'"{c}" {pg_type(df[c].dtype)}' for c in columns]
    if geometry_wkt_column:
        column_defs.append(f"geom geometry(Point, {srid})")

    cur.execute(f'DROP TABLE IF EXISTS "{table}"')
    cur.execute(f'CREATE TABLE "{table}" ({", ".join(column_defs)})')

    copy_columns = [f'"{c}"' for c in columns]
    if geometry_wkt_column:
        copy_columns.append("geom")
        df = df[columns + [geometry_wkt_column]].copy()
        df[geometry_wkt_column] = f"SRID={srid};" + df[geometry_wkt_column]
    buffer = io.StringIO()
    df.to_csv(buffer, index=False, header=False, na_rep="\\N")
    buffer.seek(0)
    cur.copy_expert(
        f'COPY "{table}" ({", ".join(copy_columns)}) FROM STDIN WITH (FORMAT csv, NULL \'\\N\')',
        buffer,
    )
    print(f"{len(df)} rows -> PostGIS {table}")


def export_postgis(con, stations_gdf, include_pairs):
    import psycopg2

    load_dotenv(config.ENV_FILE)
    db = psycopg2.connect(
        dbname=os.getenv("DB_NAME"), user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"), host=os.getenv("DB_HOST"), port=os.getenv("DB_PORT"),
    )
    try:
        with db, db.cursor() as cur:
            wgs84 = stations_gdf.to_crs("EPSG:4326")
            df = wgs84.drop(columns="geometry").copy()
            df["geom_wkt"] = wgs84.geometry.to_wkt()
            upload_dataframe(cur, df, "uca_station_metrics", geometry_wkt_column="geom_wkt")
            upload_dataframe(cur, con.execute("SELECT * FROM station_metrics_hourly").df(), "uca_station_metrics_hourly")
            upload_dataframe(cur, con.execute("SELECT * FROM service_metrics").df(), "uca_service_metrics")
            if include_pairs:
                upload_dataframe(cur, con.execute("SELECT * FROM transfer_pairs_enriched").df(), "uca_transfer_pairs")
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--postgis", action="store_true", help="also write uca_* tables to PostGIS")
    parser.add_argument("--postgis-pairs", action="store_true", help="with --postgis: also upload all transfer pairs")
    args = parser.parse_args()

    con = connect(read_only=True)
    stations = export_files(con)
    if args.postgis:
        export_postgis(con, stations, args.postgis_pairs)
    con.close()


if __name__ == "__main__":
    main()
