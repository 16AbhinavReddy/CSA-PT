cd Accuracy
cd REID-Accuracy

python ./accuracyscript.py
python ./consolidate_results.py

cd ..

cd Tracker-Accuracy

python ./tracker_accuracy.py
python ./consolidate_results.py