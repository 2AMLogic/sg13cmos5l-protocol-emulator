Fixed before any held-out run: tracker reject=3, accept=4 (protocol_tracker.hex); classify_rules.hex as committed;
8 runs x 130 switches, seeds 101..108, 150 ms mean segment (112.5-187.5 ms), traces from the frozen TEST split.
Time zero = first new-protocol edge (marker edge on the analyser + the player's planned offset, about 2 us to the trace lead-in).
A run is discarded only if the analyser's marker count is wrong; every discarded run is listed.
missed = a known protocol never accepted in its segment. wrong = any accepted name that is not the one playing,
except that a name still held from before the switch is not a new acceptance. Names in noise/silence are counted separately.
