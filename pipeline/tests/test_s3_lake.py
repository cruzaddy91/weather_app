"""The S3 lake, offline: moto fakes S3 in process, and the results must match the local lake."""

import boto3
import pandas as pd
import pytest
from moto import mock_aws
from test_pipeline import NOW, go

from weather_pipeline import score
from weather_pipeline.lake import Lake, LocalStore, S3Store, store_for

BUCKET = "weather-lake-test"


@pytest.fixture
def s3(monkeypatch):
    for k, v in {
        "AWS_ACCESS_KEY_ID": "test",
        "AWS_SECRET_ACCESS_KEY": "test",
        "AWS_DEFAULT_REGION": "us-east-1",
    }.items():
        monkeypatch.setenv(k, v)  # moto's fake credentials; never real ones
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield client


def test_store_is_chosen_by_the_root(tmp_path, s3):
    assert isinstance(store_for(tmp_path), LocalStore)
    st = store_for(f"s3://{BUCKET}/lake")
    assert isinstance(st, S3Store) and (st.bucket, st.prefix) == (BUCKET, "lake")


def test_s3_store_round_trip_and_listing(s3):
    st = S3Store(f"s3://{BUCKET}/lake", client=s3)
    assert st.read("missing.json") is None
    st.write("a/b.parquet", b"1")
    st.write("a/c.parquet", b"2")
    st.write("z.json", b"{}")
    assert st.list("a/") == ["a/b.parquet", "a/c.parquet"]
    assert st.read("a/c.parquet") == b"2"
    assert s3.list_objects_v2(Bucket=BUCKET)["KeyCount"] == 3  # all under the prefix
    assert all(o["Key"].startswith("lake/") for o in s3.list_objects_v2(Bucket=BUCKET)["Contents"])


def test_the_pipeline_on_s3_matches_the_pipeline_on_disk(tmp_path, s3, nws):
    local = Lake(tmp_path)
    remote = Lake(f"s3://{BUCKET}/lake", store=S3Store(f"s3://{BUCKET}/lake", client=s3))
    for lake in (local, remote):
        go(lake, nws)
        rep = go(lake, nws, now=NOW + pd.Timedelta(hours=1))
        assert rep["ok"] == 3
    pd.testing.assert_frame_equal(local.read_table("obs"), remote.read_table("obs"))
    pd.testing.assert_frame_equal(local.read_table("forecasts"), remote.read_table("forecasts"))
    assert local.read_json("state.json") == remote.read_json("state.json")
    later = NOW + pd.Timedelta(hours=30)
    assert score.update(local, later)[0] == score.update(remote, later)[0]


def test_rerun_on_s3_writes_no_observation_objects(s3, nws):
    remote = Lake(f"s3://{BUCKET}/lake", store=S3Store(f"s3://{BUCKET}/lake", client=s3))
    go(remote, nws)
    before = {o["Key"]: o["ETag"] for o in s3.list_objects_v2(Bucket=BUCKET, Prefix="lake/obs/")["Contents"]}
    rep = go(remote, nws)
    after = {o["Key"]: o["ETag"] for o in s3.list_objects_v2(Bucket=BUCKET, Prefix="lake/obs/")["Contents"]}
    assert before == after and all(v["obs_rows_written"] == 0 for v in rep["stations"].values())
