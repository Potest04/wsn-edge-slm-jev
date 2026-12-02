TIMEOUT(95000);

var Socket = Java.type("java.net.Socket");
var Writer = Java.type("java.io.BufferedWriter");
var OutputStreamWriter = Java.type("java.io.OutputStreamWriter");
var System = Java.type("java.lang.System");
var Long = Java.type("java.lang.Long");
var LockSupport = Java.type("java.util.concurrent.locks.LockSupport");
var socket = new Socket("127.0.0.1", BRIDGE_PORT);
socket.setTcpNoDelay(true);
var stream = new Writer(new OutputStreamWriter(socket.getOutputStream(), "UTF-8"));

function send(line) {
  stream.write(line + "\n");
  stream.flush();
}

function finish() {
  send("DONE");
  socket.close();
}

var paced = false;
var paceStartUs = 0;
var paceStartNs = 0;
var boundary = 80000;
// Schedule the first simulated cutoff from the first available mote event.
GENERATE_MSG(Math.ceil((boundary + 100) - time / 1000), "LIVE_CLOSE");
while (true) {
  if (!paced && time >= 75000000) {
    paced = true;
    paceStartUs = time;
    paceStartNs = System.nanoTime();
    GENERATE_MSG(1, "LIVE_CLOCK");
  }
  if (paced) {
    var deadline = paceStartNs + 1000 * (time - paceStartUs);
    for (var remaining = deadline - System.nanoTime(); remaining > 0;
         remaining = deadline - System.nanoTime()) {
      LockSupport.parkNanos(remaining);
    }
  }
  if (msg === "LIVE_CLOCK") {
    send("CLOCK," + time);
    GENERATE_MSG(100, "LIVE_CLOCK");
  } else if (msg === "LIVE_CLOSE") {
    send("CLOSE," + boundary + "," + time);
    if (boundary === 94000) {
      finish();
      log.testOK();
    }
    boundary += 2000;
    GENERATE_MSG(Math.ceil((boundary + 100) - time / 1000), "LIVE_CLOSE");
  } else if (msg.indexOf("WSN,") >= 0) {
    var line = time + " ID:" + id + " " + msg;
    log.log(line + "\n");
    if (msg.indexOf("WSN,GEN,") >= 0 || msg.indexOf("WSN,RECV,") >= 0) {
      send("MONO," + Long.toString(System.nanoTime()) + "," + line);
    }
  }
  YIELD();
}
