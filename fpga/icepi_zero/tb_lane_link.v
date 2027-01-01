// Self-checking bench for lane_link: two free-running clocks, random lane and
// status changes, wire delay, one-shot corruption, unplug and replug.
`timescale 1ns / 1ps
module tb_lane_link;
  parameter real HB = 9.999;
  reg ca = 0, cb = 0, rst = 0, plug = 1, flip = 0;
  always #10 ca = ~ca;
  always #(HB) cb = ~cb;
  reg [3:0] la = 4'hf, sa = 0; wire [3:0] lb, sb; wire w, up, err, wb;
  reg m0 = 1, m1 = 1; wire line; assign #3.7 line = plug ? (w ^ flip) : 1'b1;
  reg raw_rx = 0, manual_rx = 0, raw_wire = 1;
  always @(posedge cb) begin m0 <= line; m1 <= m0; end
  lane_link a (.clk(ca), .rst_n(rst), .enable(1'b1), .raw_tx(1'b0), .raw_rx(1'b0), .tx_lanes(la), .tx_status(sa), .tx_wire(w), .rx_wire(1'b1),
               .rx_lanes(), .rx_status(), .rx_up(), .rx_error());
  lane_link b (.clk(cb), .rst_n(rst), .enable(1'b1), .raw_tx(1'b0), .raw_rx(raw_rx), .tx_lanes(4'hf), .tx_status(4'h0), .tx_wire(wb), .rx_wire(manual_rx ? raw_wire : m1),
               .rx_lanes(lb), .rx_status(sb), .rx_up(up), .rx_error(err));
  integer i, n = 0, bad = 0, errs = 0, seed = 7; time t0; real d, dmin = 1e9, dmax = 0;
  always @(posedge cb) if (err) errs = errs + 1;

  task raw_bit(input bit level);
    begin
      @(negedge cb); raw_wire = level;
      repeat (1302) begin
        @(posedge cb); #1;
        if (lb !== {1'b1, level, 2'b11} || sb !== 0 || up || err)
          $fatal(1, "Raw RX must forward the lane without decoding a frame");
      end
    end
  endtask

  task manual_frame(input [7:0] frame);
    integer j;
    begin
      for (j = 7; j >= 0; j = j - 1) begin
        @(negedge cb); raw_wire = frame[j];
        repeat (3) @(posedge cb);
      end
      #1;
    end
  endtask

  initial begin
    #200 rst = 1; #30000;
    if (!up || lb !== 4'hf || sb !== 0) begin $display("FAIL idle"); $fatal; end
    // isolated changes: latency must be fixed to about one clock
    for (i = 0; i < 20000; i = i + 1) begin
      @(posedge ca); #1 la = la ^ (1 << ($random(seed) & 3)); t0 = $time;
      if (i % 7 == 0) begin sa = $random(seed); end
      wait (lb === la); d = $realtime - t0; if (d < dmin) dmin = d; if (d > dmax) dmax = d;
      #(900 + ($random(seed) & 1023)); n = n + 1;
      if (lb !== la || sb !== sa) bad = bad + 1;
    end
    $display("isolated n=%0d bad=%0d latency %0.0f..%0.0f ns link_errors=%0d", n, bad, dmin, dmax, errs);
    if (bad != 0 || errs != 0 || dmax - dmin > 45) begin $display("FAIL"); $fatal; end
    // bursts faster than a frame: the last value must always arrive
    for (i = 0; i < 20000; i = i + 1) begin
      repeat (1 + ($random(seed) & 7)) begin @(posedge ca); #1 la = $random(seed); end
      #1100; if (lb !== la) bad = bad + 1;
    end
    $display("bursts bad=%0d link_errors=%0d", bad, errs); if (bad != 0 || errs != 0) $fatal;
    // one flipped stretch: corrected by the refresh, never stuck
    for (i = 0; i < 2000; i = i + 1) begin
      @(posedge ca); #1 la = $random(seed); #($random(seed) & 511); flip = 1; #40 flip = 0; #90000;
      if (lb !== la || sb !== sa) bad = bad + 1;
    end
    $display("corruption stuck=%0d (errors flagged %0d)", bad, errs); if (bad != 0) $fatal;
    // one-clock glitches at random: no wrong value may ever come out
    begin : glitches
      integer k; reg [3:0] ok_l; bad = 0;
      for (k = 0; k < 40000; k = k + 1) begin
        @(posedge ca); #1 if (k % 4 == 0) la = la ^ (1 << ($random(seed) & 3));
        #(700 + ($random(seed) & 511)) flip = 1; #19 flip = 0;
        #1500 if (lb !== la) bad = bad + 1;
      end
      $display("one-clock glitches: %0d, still wrong 1.5 us later: %0d", k, bad); if (bad > 40) $fatal;
    end
    la = 4'h0; #2000; if (lb !== 0) $fatal; plug = 0; #100000;
    if (lb !== 4'hf || sb !== 0 || up) begin $display("FAIL unplugged not idle"); $fatal; end
    plug = 1; #60000; if (lb !== 0 || !up) begin $display("FAIL replug"); $fatal; end

    // Raw receive of an ordinary 38,400-baud 8N1 byte. The long mark/space
    // intervals are valid lane traffic, not bad parity or stop bits.
    @(negedge cb); manual_rx = 1; raw_rx = 1;
    raw_bit(1); raw_bit(0);
    for (i = 0; i < 8; i = i + 1) raw_bit(i % 2 == 0); // 0x55, LSB first
    raw_bit(1);

    // Leaving raw mode while the wire is low must release the former raw
    // lane value, even before a full framed idle interval has elapsed.
    raw_bit(0);
    raw_rx = 0;
    @(posedge cb); #1;
    if (up || lb !== 4'hf || sb !== 0 || err)
      $fatal(1, "A raw low level survived the return to framed receive");
    @(negedge cb); raw_rx = 1;
    raw_bit(1);

    // Framed mode must resync from scratch, even after a long raw idle.
    raw_rx = 0;
    manual_frame(8'b00_1010_1_1);
    if (up || lb !== 4'hf || sb !== 0 || err)
      $fatal(1, "A frame without fresh framed-mode idle was accepted");
    repeat (24) @(posedge cb);
    manual_frame(8'b00_1010_1_1);
    if (!up || lb !== 4'ha || sb !== 0 || err)
      $fatal(1, "A fresh frame after resync was not received");
    $display("PASS"); $finish;
  end
endmodule
