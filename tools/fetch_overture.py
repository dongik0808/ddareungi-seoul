"""Download one Overture Maps theme/type for the map bbox (tools/region.py) into raw/<out>.
Usage: python tools/fetch_overture.py <theme> <type> <out.parquet> [col,col,...]
Proxy: set OVERTURE_PROXY (e.g. http://127.0.0.1:42099) and OVERTURE_CA (CA bundle path) only when needed."""
import os, sys, time, pyarrow.dataset as ds, pyarrow.fs as fs, pyarrow.compute as pc, pyarrow.parquet as pq
REL = os.environ.get('OVERTURE_RELEASE', '2026-11-18.0')
theme, typ, out = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from region import W, S, E, N
kw = dict(anonymous=True, region='us-west-2', connect_timeout=30, request_timeout=120)
if os.environ.get('OVERTURE_PROXY'): kw['proxy_options'] = os.environ['OVERTURE_PROXY']
if os.environ.get('OVERTURE_CA'): kw['tls_ca_file_path'] = os.environ['OVERTURE_CA']
s3 = fs.S3FileSystem(**kw)
path = f'overturemaps-us-west-2/release/{REL}/theme={theme}/type={typ}/'
t = time.time()
d = ds.dataset(path, filesystem=s3, format='parquet')
print('files', len(d.files), round(time.time() - t, 1), flush=True)
f = (pc.field('bbox', 'xmin') < E) & (pc.field('bbox', 'xmax') > W) & (pc.field('bbox', 'ymin') < N) & (pc.field('bbox', 'ymax') > S)
cols = sys.argv[4].split(',') if len(sys.argv) > 4 else None
tbl = d.to_table(filter=f, columns=cols, batch_readahead=4, fragment_readahead=8)
print('rows', tbl.num_rows, round(time.time() - t, 1), flush=True)
pq.write_table(tbl, out)
