"""Download one Overture Maps theme/type for the Seoul bbox into raw/<out>.
Usage: python tools/fetch_overture.py <theme> <type> <out.parquet> [col,col,...]"""
import sys, time, pyarrow.dataset as ds, pyarrow.fs as fs, pyarrow.compute as pc, pyarrow.parquet as pq
REL='2026-11-18.0'
theme, typ, out = sys.argv[1], sys.argv[2], sys.argv[3]
W,S,E,N = 126.76,37.41,127.19,37.72
s3 = fs.S3FileSystem(anonymous=True, region='us-west-2',
     proxy_options='http://127.0.0.1:42099', tls_ca_file_path='/root/.ccr/ca-bundle.crt',
     connect_timeout=30, request_timeout=120)
path=f'overturemaps-us-west-2/release/{REL}/theme={theme}/type={typ}/'
t=time.time()
d = ds.dataset(path, filesystem=s3, format='parquet')
print('files', len(d.files), time.time()-t, flush=True)
f = (pc.field('bbox','xmin') < E) & (pc.field('bbox','xmax') > W) & (pc.field('bbox','ymin') < N) & (pc.field('bbox','ymax') > S)
cols = sys.argv[4].split(',') if len(sys.argv)>4 else None
tbl = d.to_table(filter=f, columns=cols, batch_readahead=4, fragment_readahead=8)
print('rows', tbl.num_rows, time.time()-t, flush=True)
pq.write_table(tbl, out)
