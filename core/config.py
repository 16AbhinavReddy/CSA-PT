import json


def load_config():
    with open("clientconfig.json") as f:
        return json.load(f)
