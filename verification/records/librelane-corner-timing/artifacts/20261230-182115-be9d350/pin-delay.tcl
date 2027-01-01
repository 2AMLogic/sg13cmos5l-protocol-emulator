set c $::env(CORNER)
set m [expr {$c eq "fast_1p32V_m40C" ? "fast_1p32V_m55C" : $c}]
read_liberty lib/sg13cmos5l_stdcell_$c.lib
read_liberty lib/RM_IHPSG13_1P_1024x16_c2_bm_bist_$m.lib
read_liberty lib/tt_2am_owl_emblem.lib
read_verilog design.v
link_design tt_um_2amlogic_protocol_emulator
read_sdc $::env(SDC)
read_spef design.spef
puts "== $c $::env(SDC)"
foreach p {uo_out[0] uio_out[0]} { foreach e {rise fall} { foreach d {max min} {
 puts "PORT $p $e $d"
 report_checks -path_delay $d -from [get_clocks clk] -${e}_to [get_ports $p] -digits 4 -format end
}}}
exit
