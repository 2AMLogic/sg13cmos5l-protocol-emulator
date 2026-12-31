// SPDX-License-Identifier: Apache-2.0
// Bit-level ICP2 simulation. The FPGA PLL is replaced by an ideal 60 MHz
// clock. Every DUT observation is recovered from the serial reply pin.
`timescale 1ps/1ps
module tb;
    reg clk = 0, ready = 0, rx = 1;
    wire tx;
    always #8333 clk = ~clk;
    demo dut (.clk(clk), .ready(ready), .rx(rx), .tx(tx));

    integer count = 0, fd;
    reg [7:0] sample;
    integer bitno;
    always @(negedge tx) begin
        repeat (30) @(posedge clk);
        if (tx !== 0) $fatal(1, "bad reply start");
        for (bitno = 0; bitno < 8; bitno = bitno + 1) begin
            repeat (60) @(posedge clk);
            sample[bitno] = tx;
        end
        repeat (60) @(posedge clk);
        if (tx !== 1 || ^sample === 1'bx) $fatal(1, "bad reply data or stop");
        $fdisplay(fd, "%02x", sample);
        count = count + 1;
    end

    task send;
        input [7:0] octet;
        integer i;
        begin
            rx = 0;
            repeat (60) @(negedge clk);
            for (i = 0; i < 8; i = i+1) begin
                rx = octet[i];
                repeat (60) @(negedge clk);
            end
            rx = 1;
            repeat (60) @(negedge clk);
        end
    endtask

    initial begin
        repeat (260000) @(posedge clk);
        $fatal(1, "timeout at reply byte %0d", count);
    end
    initial begin
        fd = $fopen("build/replies.hex", "w");
        repeat (50) @(negedge clk);
        ready = 1;
        repeat (100) @(negedge clk);
        send('ha5); send('h01); // PING
        wait (count == 8); repeat (120) @(negedge clk);
        send('ha5); send('h40); send(1); // hold reset
        wait (count == 11); repeat (120) @(negedge clk);
        send('ha5); send('h20); send('h0c); // ROM EXEC, hold reset after
        send(0); send(0); send(0); send(0); send('h4e); send('h20);
        wait (count == 18); repeat (120) @(negedge clk);
        send('ha5); send('h30); send(0); send(0); send(0); send(50);
        wait (count == 273); repeat (700) @(negedge clk);
        if (count != 273) $fatal(1, "extra reply bytes");
        $fclose(fd);
        $finish;
    end
endmodule
