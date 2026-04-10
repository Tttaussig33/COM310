(function () {
  if (window.com315BrowserControlsInstalled) {
    console.log("COM315 browser controls are already installed.");
    return;
  }

  window.com315BrowserControlsInstalled = true;

  const bridgeUrl = "http://127.0.0.1:8765/command";
  const movementKeys = new Set();
  const keyToVector = {
    w: [0, -1],
    a: [-1, 0],
    s: [0, 1],
    d: [1, 0],
  };
  const arrowShots = {
    ArrowUp: [0, -1],
    ArrowDown: [0, 1],
    ArrowLeft: [-1, 0],
    ArrowRight: [1, 0],
  };

  async function sendCommand(command) {
    try {
      await fetch(bridgeUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ command }),
      });
      console.log("[control]", command);
    } catch (error) {
      console.error("Failed to send command to local manual client.", error);
    }
  }

  function currentMoveCommand() {
    let dx = 0;
    let dy = 0;

    for (const key of movementKeys) {
      const vector = keyToVector[key];
      dx += vector[0];
      dy += vector[1];
    }

    dx = Math.max(-1, Math.min(1, dx));
    dy = Math.max(-1, Math.min(1, dy));

    if (dx === 0 && dy === 0) {
      return "STOP";
    }

    return `MOVE ${dx} ${dy}`;
  }

  function updateMovement() {
    sendCommand(currentMoveCommand());
  }

  window.addEventListener("keydown", (event) => {
    if (event.repeat) {
      return;
    }

    const key = event.key.toLowerCase();

    if (key in keyToVector) {
      event.preventDefault();
      movementKeys.add(key);
      updateMovement();
      return;
    }

    if (event.key in arrowShots) {
      event.preventDefault();
      const [dx, dy] = arrowShots[event.key];
      sendCommand(`SHOOT ${dx} ${dy}`);
      return;
    }

    if (event.key === "Shift") {
      event.preventDefault();
      movementKeys.clear();
      sendCommand("STOP");
    }
  });

  window.addEventListener("keyup", (event) => {
    const key = event.key.toLowerCase();
    if (!(key in keyToVector)) {
      return;
    }

    event.preventDefault();
    movementKeys.delete(key);
    updateMovement();
  });

  window.addEventListener("blur", () => {
    movementKeys.clear();
    sendCommand("STOP");
  });

  console.log("COM315 browser controls installed.");
  console.log("WASD moves, arrow keys shoot, Shift stops.");
})();
