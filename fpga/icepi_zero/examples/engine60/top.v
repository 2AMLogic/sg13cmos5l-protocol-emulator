// SPDX-License-Identifier: Apache-2.0
// One protocol_core with a fixed synchronous firmware ROM. Only the clock
// and USB-UART are package pins. All virtual outputs terminate in trace RAM.
`default_nettype none
module engine60_top (
    input wire clk_50mhz,
    input wire usb_rx,
    output wire usb_tx
);
    wire clk60, locked;
    pll60 u_clk (.clkin(clk_50mhz), .clkout0(clk60), .locked(locked));
    reg [5:0] por = 0;
    always @(posedge clk60)
        if (!locked) por <= 0;
        else if (!por[5]) por <= por + 1'b1;
    demo u_demo (.clk(clk60), .ready(por[5]), .rx(usb_rx), .tx(usb_tx));
endmodule

module demo (
    input wire clk, ready, rx,
    output wire tx
);
    wire rst_n, running;
    wire [7:0] pc, uo, uio, dir, od;
    wire [7:0] oe = dir | (od & ~uio);
    reg [15:0] rom [0:255];
    reg [15:0] word;
    initial $readmemh("build/pixel.rom", rom);
    always @(posedge clk) word <= rom[pc];

    protocol_core u_engine (
        .clk(clk), .rst_n(rst_n), .run_phase(running),
        .fetch_addr(pc), .rom_word(word), .instr_word(16'd0),
        .serial_loaded(1'b0), .pm_crc(16'd0),
        .port_ui_in(8'd0), .port_uio_in(8'd0),
        .port_uo_out(uo), .port_uio_out(uio), .uio_dir(dir), .uio_od(od)
    );

    host_bridge #(.CLKS_PER_BIT(60)) u_host_bridge (
        .clk(clk), .sys_rst_n(ready), .uart_rx(rx), .uart_tx(tx),
        .ui_ext_in(8'b0), .dut_rst_n(rst_n), .dut_in_run(running),
        .dut_uo_out(uo), .dut_uio_out(uio & ~od), .dut_uio_oe(oe),
        .lane_a2b_mon(4'b0), .lane_b2a_mon(4'b0), .peer_status(4'b0),
        .link_error(1'b0)
    );
endmodule
`default_nettype wire
