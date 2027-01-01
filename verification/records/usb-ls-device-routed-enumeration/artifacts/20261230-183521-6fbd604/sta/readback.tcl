set pdk $::env(PDK_ROOT)
set ext $::env(S6_EXT)
set art_dir $::env(S6_ART)
read_lef "$pdk/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lef/sg13cmos5l_tech.lef"
read_lef "$pdk/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lef/sg13cmos5l_stdcell.lef"
read_lef "$pdk/ihp-sg13g2/libs.ref/sg13g2_sram/lef/RM_IHPSG13_1P_1024x16_c2_bm_bist.lef"
read_lef "$art_dir/tt_2am_owl_emblem.lef"

read_liberty "$pdk/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_${::env(S6_CELL)}.lib"
read_liberty "$pdk/ihp-sg13g2/libs.ref/sg13g2_sram/lib/RM_IHPSG13_1P_1024x16_c2_bm_bist_${::env(S6_MEM)}.lib"

read_verilog "$art_dir/tt_2am_owl_emblem.v"
read_verilog "$ext/final/nl/tt_um_2amlogic_protocol_emulator.nl.v"
link_design tt_um_2amlogic_protocol_emulator
read_spef "$ext/final/spef/nom/tt_um_2amlogic_protocol_emulator.nom.spef"
source "$ext/reports/nom_${::env(S6_CELL)}/resolved.sdc"


puts "=== BASE"
report_worst_slack -max -digits 6
puts "=== READ"
set crc [get_nets {*pm_crc* *load_crc_bank*}]
puts "named_nets [llength $crc]"
report_checks -through $crc -to [get_ports {uo_out[*]}] -path_delay max -format full_clock_expanded -digits 6
puts "=== MUX"
report_checks -from [get_ports {ui_in[1]}] -to [get_ports {uo_out[*]}] -path_delay max -format full_clock_expanded -digits 6
puts "=== INPUT"
report_checks -from [get_ports {ui_in[0] ui_in[1] ui_in[2] ui_in[3] ui_in[7]}] -to [all_registers] -path_delay max -format full_clock_expanded -digits 6
puts "=== EARLY"
report_checks -from [get_ports {ui_in[0] ui_in[1] ui_in[2] ui_in[3] ui_in[7]}] -to [all_registers] -path_delay min -format full_clock_expanded -digits 6
exit
