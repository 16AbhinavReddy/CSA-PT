import cv2
import os
import re
import json
import base64
import requests
import argparse
import numpy as np
import pandas as pd
from tqdm import tqdm

DATASET_ROOT=r"C:\Users\Vipin Gautam.DESKTOP-CEOJEBC\Downloads\OTB50-20260504T153431Z-3-001\OTB50"
SERVER="http://127.0.0.1:5000"


###########################################################
# FIND SEQUENCES
###########################################################

def find_sequences(root):

    seq=[]

    for r,d,f in os.walk(root):

        img_dir=os.path.join(r,"img")

        gt=None

        for x in f:
            if "groundtruth" in x.lower():
                gt=os.path.join(r,x)
                break

        if os.path.exists(img_dir) and gt:
            seq.append((r,gt))

    return sorted(seq)


###########################################################
# LOAD FRAMES
###########################################################

def load_frames(seq):

    img_dir=os.path.join(seq,"img")

    imgs=sorted([
        os.path.join(img_dir,x)
        for x in os.listdir(img_dir)
        if x.lower().endswith(
            (".jpg",".png",".jpeg")
        )
    ])

    return imgs


###########################################################
# LOAD GT
###########################################################

def load_gt(gt_file):

    gt={}

    try:

        with open(gt_file) as f:
            lines=f.readlines()

    except:
        return {}

    for i,line in enumerate(lines):

        line=line.strip()

        if not line:
            continue

        vals=re.split(
            r"[,\t\s]+",
            line
        )

        try:

            vals=list(
                map(
                    float,
                    vals
                )
            )

        except:
            continue


        try:

            if len(vals)>=8:

                xs=vals[0::2]
                ys=vals[1::2]

                x1=int(min(xs))
                y1=int(min(ys))
                x2=int(max(xs))
                y2=int(max(ys))

            elif len(vals)>=4:

                x,y,w,h=vals[:4]

                x1=int(x)
                y1=int(y)

                x2=int(x+w)
                y2=int(y+h)

            else:

                continue


            if x2<=x1:
                continue

            if y2<=y1:
                continue


            gt[i+1]=[
                x1,
                y1,
                x2,
                y2
            ]

        except:
            pass


    return gt


###########################################################
# IOU
###########################################################

def compute_iou(a,b):

    xA=max(a[0],b[0])
    yA=max(a[1],b[1])

    xB=min(a[2],b[2])
    yB=min(a[3],b[3])

    inter=max(
        0,
        xB-xA
    )*max(
        0,
        yB-yA
    )

    if inter<=0:
        return 0


    areaA=(a[2]-a[0])*(a[3]-a[1])

    areaB=(b[2]-b[0])*(b[3]-b[1])

    return inter/(
        areaA+
        areaB-
        inter+
        1e-6
    )


###########################################################
# CLIENT
###########################################################

class TrackerClient:

    def __init__(self):

        self.session=requests.Session()

        self.predict=SERVER+"/predict"

        self.clear_url=SERVER+"/clear"

        self.suspect=None


    def encode(self,img):

        ok,buffer=cv2.imencode(
            ".jpg",
            img
        )

        if not ok:
            return None

        return base64.b64encode(
            buffer
        ).decode()


    def initialize(
        self,
        frame,
        crop
    ):

        self.suspect=self.encode(
            crop
        )

        payload={

            "image":
            self.encode(frame),

            "suspect_img":
            self.suspect,

            "suspect_feat_img":
            None
        }

        r=self.session.post(
            self.predict,
            json=payload,
            timeout=30
        )

        return r.json()


    def track(self,frame):

        payload={

            "image":
            self.encode(frame),

            "suspect_img":
            self.suspect,

            "suspect_feat_img":
            None
        }

        r=self.session.post(
            self.predict,
            json=payload,
            timeout=30
        )

        return r.json()


    def reid(self,frame):

        payload={

            "image_data":{

                "0":
                self.encode(frame)
            },

            "suspect_img":
            self.suspect,

            "suspect_feat_img":
            None
        }

        r=self.session.post(
            self.predict,
            json=payload,
            timeout=30
        )

        return r.json()


    def clear(self):

        try:

            self.session.post(
                self.clear_url,
                timeout=10
            )

        except:
            pass


###########################################################
# PARSE RESPONSE
###########################################################

def parse_bbox(resp):

    try:

        if "ReidStatus" in resp:
            return None


        first=list(
            resp.values()
        )[0]


        if isinstance(
            first,
            list
        ):

            if len(first)==4:

                return list(
                    map(
                        int,
                        first
                    )
                )


        try:

            df=pd.DataFrame(
                resp
            )

            vals=df.T.values[0]

            return list(
                map(
                    int,
                    vals
                )
            )

        except:
            pass


    except:
        pass


    return None


###########################################################
# TRACK
###########################################################

def track_sequence(
    frames,
    gt,
    client,
    show=False
):

    if len(gt)==0:

        print(
            "Empty GT"
        )

        return {}


    start=min(
        gt.keys()
    )

    end=min(
        max(gt.keys()),
        len(frames)
    )


    frame=cv2.imread(
        frames[start-1]
    )

    if frame is None:
        return {}


    x1,y1,x2,y2=gt[start]

    h,w=frame.shape[:2]

    x1=max(
        0,
        x1
    )

    y1=max(
        0,
        y1
    )

    x2=min(
        w,
        x2
    )

    y2=min(
        h,
        y2
    )


    crop=frame[
        y1:y2,
        x1:x2
    ]

    if crop.size==0:

        print(
            "Empty crop"
        )

        return {}


    client.initialize(
        frame,
        crop
    )


    preds={}
    reid=False


    for fid in tqdm(
        range(
            start,
            end+1
        ),
        leave=False
    ):

        frame=cv2.imread(
            frames[fid-1]
        )

        if frame is None:
            continue


        try:

            if reid:

                resp=client.reid(
                    frame
                )

            else:

                resp=client.track(
                    frame
                )


            if resp.get(
                "ReidStatus"
            ):

                reid=True
                continue

            reid=False


            box=parse_bbox(
                resp
            )

            if box:

                preds[fid]=box


        except Exception:

            continue


        if show:

            vis=frame.copy()

            if fid in gt:

                g=gt[fid]

                cv2.rectangle(
                    vis,
                    (g[0],g[1]),
                    (g[2],g[3]),
                    (0,255,0),
                    2
                )

            if fid in preds:

                p=preds[fid]

                cv2.rectangle(
                    vis,
                    (p[0],p[1]),
                    (p[2],p[3]),
                    (0,0,255),
                    2
                )

            cv2.imshow(
                "tracking",
                vis
            )

            if cv2.waitKey(1)==27:
                break


    client.clear()

    return preds


###########################################################
# METRICS
###########################################################

def compute_metrics(
    gt,
    preds
):

    TP=FP=FN=0

    ious=[]

    frames=sorted(
        set(gt)|
        set(preds)
    )

    for f in frames:

        g=gt.get(f)

        p=preds.get(f)

        if g and p:

            iou=compute_iou(
                g,
                p
            )

            if iou>=0.5:

                TP+=1

                ious.append(
                    iou
                )

            else:

                FP+=1

        elif g:

            FN+=1

        elif p:

            FP+=1


    precision=TP/(TP+FP+1e-6)

    recall=TP/(TP+FN+1e-6)

    f1=(
        2*
        precision*
        recall/
        (
            precision+
            recall+
            1e-6
        )
    )

    miou=np.mean(
        ious
    ) if ious else 0


    return {

        "precision":
        precision,

        "recall":
        recall,

        "f1":
        f1,

        "iou":
        miou,

        "TP":
        TP,

        "FP":
        FP,

        "FN":
        FN,

        "tp_ious":
        ious
    }


###########################################################
# MAIN
###########################################################

def main():

    parser=argparse.ArgumentParser()

    parser.add_argument(
        "--show",
        action="store_true"
    )

    args=parser.parse_args()

    client=TrackerClient()

    sequences=find_sequences(
        DATASET_ROOT
    )

    print(
        f"\n✅ Found {len(sequences)} sequences\n"
    )

    results={}
    TP=FP=FN=0
    allious=[]


    for seq,gtf in tqdm(
        sequences,
        desc="Sequences"
    ):

        name=os.path.basename(
            seq
        )

        print(
            "\n📂",
            name
        )

        frames=load_frames(
            seq
        )

        gt=load_gt(
            gtf
        )

        preds=track_sequence(
            frames,
            gt,
            client,
            args.show
        )


        if len(preds)==0:

            print(
                "No predictions"
            )

            continue


        m=compute_metrics(
            gt,
            preds
        )

        results[name]={

            "precision":
            m["precision"],

            "recall":
            m["recall"],

            "f1":
            m["f1"],

            "iou":
            m["iou"]
        }

        TP+=m["TP"]
        FP+=m["FP"]
        FN+=m["FN"]

        allious.extend(
            m["tp_ious"]
        )


    output={

        "per_sequence":
        results,

        "overall":{

            "precision":
            TP/(TP+FP+1e-6),

            "recall":
            TP/(TP+FN+1e-6),

            "f1":
            (2*(TP/(TP+FP+1e-6))*(TP/(TP+FN+1e-6)))/
            ((TP/(TP+FP+1e-6))+(TP/(TP+FN+1e-6))+1e-6),

            "iou":
            np.mean(allious)
            if allious else 0,

            "TP":
            TP,

            "FP":
            FP,

            "FN":
            FN
        }
    }

    with open(
        "results_otb.json",
        "w"
    ) as f:

        json.dump(
            output,
            f,
            indent=4
        )


    print(
        "\nDONE"
    )


if __name__=="__main__":
    main()