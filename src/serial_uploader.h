#pragma once

// Poll USB CDC Serial for Web Serial control / upload commands.
// Safe to call continuously from both playback wait loops and idle loop.
void serialUploaderPoll();
