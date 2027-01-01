"""replay_leg.py <gates|typ|slow|fast>: the shorter transfer replay from the serial loader defaults, run from the repo root."""
import sys,os,json,subprocess,gzip,re,shutil
from pathlib import Path
REPO=Path.cwd(); sys.path.insert(0,str(REPO/'flow')); leg=sys.argv[1]
from usb_ls_rx_netlist import prepare,sha
import usb_ls_device_cvc as C
RT=REPO/'verification/records/firmware-usb-ls-device/artifacts/20261230-143147-29067f9/replay-transfers.py'
d=REPO/'flow/post-layout-sdf/usb-replay'/leg; d.mkdir(parents=True,exist_ok=True); pdk=Path(os.environ['PDK_ROOT']).resolve()
subprocess.run([sys.executable,RT,'prepare',d],check=True)
def go(a,log):
    with open(d/log,'w') as o: subprocess.run([str(x) for x in a],cwd=d,stdout=o,stderr=subprocess.STDOUT,check=True)
    return (d/log).read_text()
if leg=='gates':
    i=prepare(d,pdk,[]); m=i['doc']; (d/'prepare.json').write_text(json.dumps(m,indent=2)+'\n')
    flags=['-g2012','-DFUNCTIONAL','-s','host_tile']
    go(['iverilog',*flags,'-o','sim.vvp',C.HOST,i['sim'],i['stdcell'],i['udp'],i['wrapper']],'build.log')
    log=go(['vvp','sim.vvp'],'simulation.log'); s=dict(simulator='Icarus 13.0',source_netlist=sha(i['sim']),flags=flags)
else:
    i,cells,sdf,s=C.prepare_inputs(d,pdk,C.LEGS[leg])
    b=go([os.environ['CVC_BIN'],'+notimingchecks',C.HOST,i['sim'],cells,i['udp'],i['wrapper'],'+sdf_annotate',str(sdf)+'+host_tile.dut'],'build.log')
    log=go(['./cvcsim'],'simulation.log')
    for t in (b,log): assert ' ERROR** ' not in t and ' FATAL** ' not in t
    s.update(simulator='OSS CVC 7.00b',source_commit='1c5e043ec33ef6f1fdbf38565501c944893a83cf',local_patch='v_ms.c:6724 malloc(size) -> calloc(1, size)',compiler_sha256=sha(Path(os.environ['CVC_BIN'])),compilation_flags=['+notimingchecks','+sdf_annotate','paths.sdf+host_tile.dut'])
r=re.search(r'PASS entire host stream (\d+)',log); assert r and 'FAIL ' not in log,log[-500:]
subprocess.run([sys.executable,RT,'grade',d],check=True)
bus=json.loads((d/'bus.json').read_text())
if leg!='gates': assert all(0.05<x['first_k_ns']%20<16 for x in bus['replies'])
s.update(command_stream_sha256=sha(d/'commands.txt'),trace_sha256=sha(d/'pins.txt'),host_result=r[0],simulated_ps=int(r[1]))
o=REPO/'flow/ev'/('replay-'+leg); o.mkdir()
(o/'simulator.json').write_text(json.dumps(s,indent=2)+'\n')
for n in ('prepare.json','expected.json','bus.json'): shutil.copyfile(d/n,o/n)
(o/'pins.txt.gz').write_bytes(gzip.compress((d/'pins.txt').read_bytes(),mtime=0)); print(leg,len(bus['replies']),'replies graded, zero contention',r[0])
