// Verification only. Two separately clocked instances in hop.cpp.
// The observer samples actual writes, including repeated 0xc0 verdicts.
`default_nettype none
module hop_board (
    input wire clk, rst_n,
    input wire [7:0] ui, pads,
    input wire flash_en, wr,
    input wire [13:0] addr,
    input wire [7:0] data,
    output wire [7:0] status, drive,
    output reg [7:0] verdict,
    output wire listening, talking, miso_oe
);
    wire [7:0] oe, out;
    wire miso, active;
    assign drive = out | ~oe;
    spi_flash_bram flash (
        .clk(clk), .rst_n(rst_n), .enable(flash_en),
        .wr_en(wr), .wr_addr(addr), .wr_data(data),
        .spi_cs_n(drive[0]), .spi_mosi(drive[1]), .spi_sck(oe[3] & out[3]),
        .spi_miso(miso), .spi_miso_oe(active)
    );

    tt_um_2amlogic_protocol_emulator chip (
        .clk(clk), .rst_n(rst_n), .ena(1'b1),
        .ui_in(ui), .uo_out(status), .uio_out(out), .uio_oe(oe),
        .uio_in({pads[7:3], active ? miso : pads[2], pads[1:0]})
    );

    assign listening = chip.eng1_enabled | chip.eng3_enabled;
    assign talking = chip.eng2_enabled;
    assign miso_oe = oe[6];
    always @(posedge clk) begin
        if (chip.mbox_w1 && chip.mbox_dest_1 == 0)
            verdict <= chip.eng1_wdata;
        else if (chip.mbox_w3 && chip.mbox_dest_3 == 0)
            verdict <= chip.eng3_wdata;
        else
            verdict <= 0;
    end
endmodule
`default_nettype wire
