import zmq
import time
import json
import multiprocessing as mp
import sys
import logging

from servermodules.helperFunctions import decode_batch_frames
import msgpack_numpy as m
m.patch()

with open("serverconfig.json", "r") as f:
    serverconfiguration = json.load(f)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)


# -----------------------------
# Worker Process
# -----------------------------
def run_zmq_server(port, stop_event):

    from servermodules.ServerModule import Server
    from MetricsLogger import MetricsLogger
    metricslogger = MetricsLogger(serverconfiguration, "1", 30)
    serverInstance = Server(serverconfiguration, metricslogger)

    context = zmq.Context(io_threads=1)
    socket = context.socket(zmq.ROUTER)

    socket.setsockopt(zmq.RCVHWM, 100)
    socket.setsockopt(zmq.SNDHWM, 100)
    socket.setsockopt(zmq.LINGER, 0)
    socket.setsockopt(zmq.IMMEDIATE, 1)

    socket.bind(f"tcp://*:{port}")
    print(f"[ZMQ] Listening on port {port}")

    poller = zmq.Poller()
    poller.register(socket, zmq.POLLIN)

    try:
        while not stop_event.is_set():

            socks = dict(poller.poll(100))  # 100ms timeout

            if socket in socks and socks[socket] == zmq.POLLIN:

                identity, data = socket.recv_multipart()

                # ---- Decode ----
                start = time.perf_counter()
                decoded = decode_batch_frames(data)
                decode_time = time.perf_counter() - start

                # ---- Process ----
                start = time.perf_counter()
                mode = decoded["mode"]

                try:
                    if mode == "CLEAR":
                        result = serverInstance.clear_registry(decoded)
                    elif mode == "REID":
                        t1 = time.time()
                        result = serverInstance.predictREID(decoded)
                        t2 = time.time()
                        # print("REID Mode time:",t2-t1)
                    elif mode == "INITIATE_TRACKING":
                        result = serverInstance.predict_initiate_tracking(decoded)
                    elif mode == "TRACKING":
                        t1 = time.time()
                        result = serverInstance.predict_tracking(decoded)
                        t2 = time.time()
                        # print("Tracking Mode time:",t2-t1)
                    else:
                        raise ValueError(f"Unknown mode {mode}")

                except Exception as e:
                    result = json.dumps({
                        "main_data": {"error": str(e)},
                        "currentsuspectscount":
                            serverInstance.register.total_suspects()
                    })

                process_time = time.perf_counter() - start

                if serverconfiguration.get("Logging", 0) == 1:
                    metricslogger.log("Frame_Decode_Server_Time", decode_time)
                    metricslogger.log("Server_Side_Processing_Time", process_time)

                socket.send_multipart([
                    identity,
                    result.encode("utf-8")
                ])

    finally:
        socket.close(0)
        context.term()
        print(f"[ZMQ] Port {port} closed cleanly.")


def run_http_server(port, stop_event):

    from flask import Flask, request, jsonify
    import time
    import json

    from servermodules.ServerModule import Server
    from MetricsLogger import MetricsLogger
    from servermodules.helperFunctions import decode_batch_frames

    metricslogger = MetricsLogger(serverconfiguration, "1", 30)
    serverInstance = Server(serverconfiguration, metricslogger)

    app = Flask(__name__)

    @app.route("/process", methods=["POST"])
    def process_request():

        try:
            raw_data = request.data

            # ---- Decode ----
            start = time.perf_counter()
            decoded = decode_batch_frames(raw_data)
            decode_time = time.perf_counter() - start

            # ---- Process ----
            start = time.perf_counter()
            mode = decoded["mode"]

            if mode == "CLEAR":
                result = serverInstance.clear_registry(decoded)
            elif mode == "REID":
                result = serverInstance.predictREID(decoded)
            elif mode == "INITIATE_TRACKING":
                result = serverInstance.predict_initiate_tracking(decoded)
            elif mode == "TRACKING":
                result = serverInstance.predict_tracking(decoded)
            else:
                raise ValueError(f"Unknown mode {mode}")

            process_time = time.perf_counter() - start

            if serverconfiguration.get("Logging", 0) == 1:
                metricslogger.log("Frame_Decode_Server_Time", decode_time)
                metricslogger.log("Server_Side_Processing_Time", process_time)

            if isinstance(result, dict) and "main_data" in result:
                return jsonify(result)   # already wrapped → don't wrap again

            return jsonify({"main_data": result})

        except Exception as e:
            return jsonify({
                "main_data": {"error": str(e)},
                "currentsuspectscount":
                    serverInstance.register.total_suspects()
            })

    print(f"[HTTP] Listening on port {port}")
    app.run(host="0.0.0.0", port=port, threaded=True)




def run_websocket_server(port, stop_event):

    import asyncio
    import websockets
    import json
    import time

    from servermodules.ServerModule import Server
    from MetricsLogger import MetricsLogger
    from servermodules.helperFunctions import decode_batch_frames

    metricslogger = MetricsLogger(serverconfiguration, "1", 30)
    serverInstance = Server(serverconfiguration, metricslogger)

    async def handler(websocket):

        try:
            async for message in websocket:

                # ---- Decode ----
                start = time.perf_counter()
                decoded = decode_batch_frames(message)
                decode_time = time.perf_counter() - start

                # ---- Process ----
                start = time.perf_counter()
                mode = decoded["mode"]

                if mode == "CLEAR":
                    result = serverInstance.clear_registry(decoded)
                elif mode == "REID":
                    result = serverInstance.predictREID(decoded)
                elif mode == "INITIATE_TRACKING":
                    result = serverInstance.predict_initiate_tracking(decoded)
                elif mode == "TRACKING":
                    result = serverInstance.predict_tracking(decoded)
                else:
                    raise ValueError(f"Unknown mode {mode}")

                process_time = time.perf_counter() - start

                if serverconfiguration.get("Logging", 0) == 1:
                    metricslogger.log("Frame_Decode_Server_Time", decode_time)
                    metricslogger.log("Server_Side_Processing_Time", process_time)

                if isinstance(result, dict) and "main_data" in result:
                    await websocket.send(json.dumps(result))
                else:
                    await websocket.send(json.dumps({"main_data": result}))

        except Exception as e:
            await websocket.send(json.dumps({
                "main_data": {"error": str(e)},
                "currentsuspectscount":
                    serverInstance.register.total_suspects()
            }))

    async def main():
        async with websockets.serve(
            handler,
            "0.0.0.0",
            port,
            max_size=None,
            ping_interval=None
        ):
            print(f"[WEBSOCKET] Listening on port {port}")
            await asyncio.Future()

    asyncio.run(main())

# -----------------------------
# MAIN ENTRY
# -----------------------------
if __name__ == "__main__":

    mp.set_start_method("spawn", force=True)

    ports = serverconfiguration["ports"]
    protocol = serverconfiguration.get("protocol", "zeromq").lower()

    ports = ports[protocol]

    processes = []
    stop_event = mp.Event()

    # -----------------------------
    # SELECT SERVER FUNCTION
    # -----------------------------
    if protocol == "zeromq":
        target_fn = run_zmq_server

    elif protocol == "http":
        target_fn = run_http_server

    elif protocol == "websocket":
        target_fn = run_websocket_server

    else:
        raise ValueError(f"Unsupported protocol: {protocol}")

    print(f"[MAIN] Starting server with protocol: {protocol}")

    # -----------------------------
    # START PROCESSES
    # -----------------------------
    try:
        for port in ports:
            p = mp.Process(
                target=target_fn,
                args=(port, stop_event)
            )
            p.start()
            processes.append(p)

        while True:
            time.sleep(1)

    except KeyboardInterrupt:
        print("\n[MAIN] Ctrl+C received. Stopping workers...")
        stop_event.set()

        for p in processes:
            p.join()

        print("[MAIN] Shutdown complete.")