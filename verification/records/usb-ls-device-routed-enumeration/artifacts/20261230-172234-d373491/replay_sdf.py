"""replay_sdf.py <typ|slow|fast>: transfer replay on the routed corner in Icarus (SDF annotated), run from the repo root.

Needs PDK_ROOT and a finished `flow/usb_ls_device_netlist.py LEG --timing-controls`, whose klt run prepared the SDF files used here.
With a second argument, a folder holding pins.txt and simulation.log, it grades a vvp run made on another machine.
"""
import sys,os,json,subprocess,gzip,re,shutil
from pathlib import Path
REPO=Path.cwd(); sys.path.insert(0,str(REPO/'flow')); leg=sys.argv[1]
from usb_ls_rx_netlist import prepare,sha
import usb_ls_device_cvc as C
RT=REPO/'verification/records/firmware-usb-ls-device/artifacts/20261230-143147-29067f9/replay-transfers.py'
d=REPO/'flow/post-layout-sdf/usb-replay-icarus'/leg; d.mkdir(parents=True,exist_ok=True)
subprocess.run([sys.executable,RT,'prepare',d],check=True)
corner=C.LEGS[leg]; i=prepare(d,Path(os.environ['PDK_ROOT']).resolve(),[corner])
K=REPO/'flow/post-layout-sdf/usb-ls-device'/(leg+'-timing-controls')
assert sha(K/'sdf'/f'{corner}.normalized.sdf')==i['doc']['sdf'][corner]['normalized_sha256']
ann=''
for n in ('klt_sdf_safe.sdf','klt_sdf_deferred_bus_ports.sdf'):   # the files klt gave Icarus for this same SDF
    shutil.copyfile(K/'.klt/functional-verification'/n,d/n); ann+=f'    $sdf_annotate("{n}", host_tile.dut);\n'
(d/'annotate.v').write_text('module annotate;\n  initial begin\n'+ann+'  end\nendmodule\n')
flags=['-g2012','-gspecify','-Ttyp','-ginterconnect','-s','host_tile','-s','annotate']
def go(a,log):
    with open(d/log,'w') as o: subprocess.run([str(x) for x in a],cwd=d,stdout=o,stderr=subprocess.STDOUT,check=True)
    return (d/log).read_text()
b=go(['iverilog',*flags,'-o','sim.vvp',C.HOST,i['sim'],i['stdcell'],i['udp'],i['wrapper'],'annotate.v'],'build.log')
if len(sys.argv)>2:
    for n in ('pins.txt','simulation.log'): shutil.copyfile(Path(sys.argv[2])/n,d/n)
    log=(d/'simulation.log').read_text()
else: log=go(['vvp','sim.vvp'],'simulation.log')
r=re.search(r'PASS entire host stream (\d+)',log); assert r and 'FAIL ' not in log,log[-500:]
subprocess.run([sys.executable,RT,'grade',d],check=True)
bus=json.loads((d/'bus.json').read_text()); assert all(0.05<x['first_k_ns']%20<16 for x in bus['replies'])
text=(d/'klt_sdf_safe.sdf').read_text()+(d/'klt_sdf_deferred_bus_ports.sdf').read_text()
from collections import Counter
w=Counter(re.sub(r'\d+|`[^`]*`|"[^"]*"','N',l.split(': ',1)[-1])[:110] for l in (b+log).splitlines() if 'SDF' in l or 'arning' in l)
s=dict(simulator='Icarus 13.0',flags=flags,corner=corner,sdf_preparation='klt 0.10.14 split (klt_sdf_safe.sdf, then klt_sdf_deferred_bus_ports.sdf)',normalized_sdf_sha256=i['doc']['sdf'][corner]['normalized_sha256'],iopaths=text.count('(IOPATH '),interconnects=text.count('(INTERCONNECT '),warnings=dict(w.most_common(12)),
  command_stream_sha256=sha(d/'commands.txt'),trace_sha256=sha(d/'pins.txt'),host_result=r[0],simulated_ps=int(r[1]))
o=REPO/'flow/ev'/('replay-'+leg); o.mkdir()
(o/'simulator.json').write_text(json.dumps(s,indent=2)+'\n')
for n in ('prepare.json','expected.json','bus.json'): shutil.copyfile(d/n,o/n)
(o/'pins.txt.gz').write_bytes(gzip.compress((d/'pins.txt').read_bytes(),mtime=0)); print(leg,len(bus['replies']),'replies graded, zero contention',r[0])
