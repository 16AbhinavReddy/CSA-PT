# CSA-PT

**Computing System Architecture for Scalable Person Tracking Across Cameras**

---

## Overview

The repository supports training and evaluation on the following benchmark datasets:

- MCMPT
- OTB-50

---

## Features
## Repository Structure

```
CSA-PT/
│
├── Accuracy/
├── aligned/
├── producer/
│   ├── producer.py
│   ├── camerarecommender.py
│   └── http_transport.py
│   ├── websocket_transport.py
│   └── zeromq_transport.py
├── renderer/
│   ├── renderer.py
├── servermodules/
│   ├── models/
│   ├── ServerModule.py
│   ├── SuspectRegistry.py
│   └── modifiedalignedreid.py
│   ├── helperFunctions.py
├── readers/
│   ├── base_reader.py
│   ├── opencv_reader.py
│   └── pyav_reader.py
│   ├── rtsp_reader.py
├── core/
├── log/
├── metrics/
├── clientconfig.json
├── serverconfig.json
├── MetricsLogger.py
├── main.py
├── server.py
├── requirements/
│   ├── server-requirements.txt
│   ├── client-requirements.txt
└── README.md
```

---

## Requirements

You can find seperate requirements to install for server and client processes.

Install dependencies

```bash
pip install -r requirements/server-requirements.txt
pip install -r requirements/client-requirements.txt
```

Once you install the server dependencies, make sure you install the following versions of PyTorch

```bash
pip install torch==2.1.2 torchvision==0.16.2 --index-url https://download.pytorch.org/whl/cu118
```
---

## Dataset Preparation

Download the datasets from their official sources.

Supported datasets:

- MCMPT
- OTB-50

Once downloaded, make sure you provide the paths of all the videos in the ``video_files`` parameter in ``clientconfig.json`` file

---

## Run locally

Use two terminals from the repository root.

Start the inference server first:

```powershell
python server.py
```

Then start the client and video wall:

```powershell
python main.py
```

---

Configuration files can be accessed at

```
clientconfig.json
serverconfig.json
```

---

## Acknowledgements

This work builds upon several excellent open-source person re-identification and various system level frameworks. We thank the authors for making their implementations publicly available.

---

## Contact

1. **Vipin Gautam** (vipin24231104@iitgoa.ac.in)
2. **Nidamanuri Sai Adarsh** (adarshkln5@gmail.com)
3. **Abhinav Reddy Gutha** (26M0801@iitb.ac.in)
4. **Sharad Sinha** (sharad@iitgoa.ac.in)
5. **Shitala Prasad** (shitala@iitgoa.ac.in)

For questions regarding the implementation, please open an Issue on GitHub.
