// Two-chip 1-Wire testbench fixture for issue #904 (`request-firmware-onewire-device.json`).
//
// Instantiates two unmodified `tt_um_2amlogic_protocol_emulator` chips so
// `verification/test_firmware_onewire_device.py` can grade `onewire_device.hex`
// first on the primary chip (`u_device`, exposed on top-level ports while the
// peer chip `ctrl` is held in reset) against the independent datasheet
// controller/checker, and then run a live two-chip conversation on one shared
// pulled-up open-drain DQ wire (`uio[3]`) between `u_device`
// (`onewire_device.hex`, running continuously) and `ctrl`
// (`onewire_master.hex`, reset and re-run across multiple temperature reads).
`timescale 1ns/1ps

module onewire_two_chip_peer (
    input  wire       clk,
    output wire [7:0] uo_out,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe
);
    reg       rst_n  = 1'b0;
    reg       ena    = 1'b1;
    reg [7:0] ui_in  = 8'h00;
    reg [7:0] uio_in = 8'h00;

    tt_um_2amlogic_protocol_emulator u_top (
        .ui_in  (ui_in),
        .uo_out (uo_out),
        .uio_in (uio_in),
        .uio_out(uio_out),
        .uio_oe (uio_oe),
        .ena    (ena),
        .clk    (clk),
        .rst_n  (rst_n)
    );
endmodule

module onewire_two_chip_top (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
    tt_um_2amlogic_protocol_emulator u_device (
        .ui_in  (ui_in),
        .uo_out (uo_out),
        .uio_in (uio_in),
        .uio_out(uio_out),
        .uio_oe (uio_oe),
        .ena    (ena),
        .clk    (clk),
        .rst_n  (rst_n)
    );

    wire [7:0] ctrl_uo_out;
    wire [7:0] ctrl_uio_out;
    wire [7:0] ctrl_uio_oe;

    onewire_two_chip_peer ctrl (
        .clk    (clk),
        .uo_out (ctrl_uo_out),
        .uio_out(ctrl_uio_out),
        .uio_oe (ctrl_uio_oe)
    );
endmodule
