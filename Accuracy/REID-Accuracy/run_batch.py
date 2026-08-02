import os

commands = [
    {
        "video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/0auto_converted.mp4",
        "gt": "./finaldatasetlabels/0.txt",
        "start": 4000,
        "end": 7000
    }
]

for i, cfg in enumerate(commands):

    out_dir = f"results/video_{i}"
    os.makedirs(out_dir, exist_ok=True)

    cmd = f"""
    python accuracyscript.py \
        --video {cfg['video']} \
        --gt {cfg['gt']} \
        --ref Abhinav:./suspects/Abhinav.png \
        --ref Chakra:./suspects/Chakra.png \
        --start_frame {cfg['start']} \
        --end_frame {cfg['end']} \
        --out_dir {out_dir}
    """

    os.system(cmd)