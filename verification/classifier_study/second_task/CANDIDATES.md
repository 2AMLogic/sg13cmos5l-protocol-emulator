# Second task: candidates and choice

Status: **chosen** (issue #920). Scored against
[`CRITERIA.md`](CRITERIA.md) as committed in `346abb397`, which precedes
this file. Every source was read on 2026-12-24.

No arm of the study, and no stand-in for one, was run on any candidate. No
candidate's data was downloaded before the choice was made. The UEA archive's
member pages show published accuracies; they were seen and play no part, and
no criterion has a term for them.

## Summary

| Candidate | C1 unrelated | C2 licence | C3 prefix | C4 machine | C5 data | C6 groups | Result |
|---|---|---|---|---|---|---|---|
| Human Activity Recognition Using Smartphones (UCI 240) | pass | pass | pass | pass | pass | pass | **passes** |
| Spoken Arabic Digit (UCI 195) | pass | pass | pass | fail | not reached | fail | fails |
| Character Trajectories (UCI 175) | pass | pass | pass | not shown | fail | fail | fails |
| UCR and UEA classification archives | pass | fail | pass | varies | varies | fail | fails |

**Chosen: Human Activity Recognition Using Smartphones.** It is the only
candidate that passes, so the rule for several passing candidates was not
needed.

## 1. Human Activity Recognition Using Smartphones

- **Source.** UCI Machine Learning Repository, dataset 240, donated
  2012-12-09. <https://archive.ics.uci.edu/dataset/240/human+activity+recognition+using+smartphones>,
  DOI `10.24432/C54S4K`.
- **Licence.** CC BY 4.0, stated on that page: "This dataset is licensed
  under a Creative Commons Attribution 4.0 International (CC BY 4.0) license.
  This allows for the sharing and adaptation of the datasets for any purpose,
  provided that the appropriate credit is given." Legal code linked from the
  page: <https://creativecommons.org/licenses/by/4.0/legalcode>. Read on
  2026-12-24. Redistribution is allowed with attribution.
- **Access.** One direct link, no account: `UCI HAR Dataset.zip`, 58.2 MB,
  at `https://archive.ics.uci.edu/static/public/240/human+activity+recognition+using+smartphones.zip`.

| Criterion | Result | Basis, from the page |
|---|---|---|
| C1 | pass | The labels are six activities of daily living: walking, walking upstairs, walking downstairs, sitting, standing, lying. |
| C2 | pass | Licence and access above. |
| C3 | pass | 30 volunteers wore a smartphone on the waist. The sensors were sampled at "a constant rate of 50Hz" and cut into "fixed-width sliding windows of 2.56 sec and 50% overlap (128 readings/window)". Each record has "its activity label", assigned manually from video. The label therefore names the activity carried out over the whole window, and any prefix is a sample of it. Three of the six activities are postures, which differ at every sample, and three are repeated motions. |
| C4 | pass | Channels: "triaxial acceleration from the accelerometer (total acceleration) and the estimated body acceleration" and "triaxial angular velocity from the gyroscope". That is nine channels in three groups of one sensor each. The first group has three, which is four or fewer. Classes: six. Length: 128 samples. |
| C5 | pass, estimated | The page gives 10,299 windows and says 70 % of the volunteers produced the training set and 30 % the test set. With 50 % overlap about half the windows are independent (rule S4). That gives about 1,545 for test (30 % of the groups), and of the remaining 21 subjects, 5 for validation (about 860 windows) and 16 for training (about 2,750). These are estimates from the page's counts; the importer measures the real counts against the same minima and stops if one is short. |
| C6 | pass | Each record has "an identifier of the subject who carried out the experiment". 30 subjects, which is ten or more. |

## 2. Spoken Arabic Digit

- **Source.** UCI Machine Learning Repository, dataset 195, donated
  2010-09-12. <https://archive.ics.uci.edu/dataset/195/spoken+arabic+digit>,
  DOI `10.24432/C52C9Q`.
- **Licence.** CC BY 4.0, stated on that page in the same words as above.
  Read on 2026-12-24. Redistribution is allowed with attribution.
- **Access.** A direct link, no account. Files listed: `Train_Arabic_Digit.txt`,
  `Test_Arabic_Digit.txt`, `documentation.html`.

| Criterion | Result | Basis, from the page |
|---|---|---|
| C1 | pass | The labels are ten spoken Arabic digits. |
| C2 | pass | Licence and access above. |
| C3 | pass | 8,800 series of "10 digits x 10 repetitions x 88 speakers". Each line is one analysis frame of 13 coefficients, in time order, and each series is one spoken digit. |
| C4 | **fail** | 13 channels, the 13 mel-frequency cepstral coefficients. The page names no smaller group of channels that forms one sensor, so the channel rule cannot reduce them. Ten classes, which is more than eight. The page does not state the length of a series. |
| C5 | not reached | 8,800 series would be enough if groups were known. |
| C6 | **fail** | The page says the speakers were 44 men and 44 women but describes no identifier of the speaker for each series. Its file list has no speaker file. |

## 3. Character Trajectories

- **Source.** UCI Machine Learning Repository, dataset 175, donated
  2008-08-19. <https://archive.ics.uci.edu/dataset/175/character+trajectories>,
  DOI `10.24432/C58G7V`.
- **Licence.** CC BY 4.0, stated on that page in the same words as above.
  Read on 2026-12-24. Redistribution is allowed with attribution.
- **Access.** A direct link, no account. Files listed: `mixoutALL_shifted.mat`,
  `trajectories.names`.

| Criterion | Result | Basis, from the page |
|---|---|---|
| C1 | pass | The labels are written characters. |
| C2 | pass | Licence and access above. |
| C3 | pass | Each sample is "a 3-dimensional pen tip velocity trajectory" with "T columns", captured at 200 Hz. One label per character stroke. |
| C4 | not shown | Three channels: x, y and pen tip force. The page does not state how many characters there are or how long a sample is in samples. The label key is inside the archive (`consts.charlabels`), so the page alone does not show that this criterion passes. |
| C5 | **fail** | 2,858 samples in all, fewer than the 3,400 the three splits need. |
| C6 | **fail** | "All samples are from the same writer". There is one group, and nothing to split by. |

## 4. UCR and UEA time series classification archives

- **Source.** The UCR Time Series Classification Archive:
  <https://www.cs.ucr.edu/~eamonn/time_series_data_2018/>. The multivariate
  UEA archive and the combined listing:
  <https://www.timeseriesclassification.com/dataset.php>. Three member pages
  were read: `description.php?Dataset=Epilepsy`, `=BasicMotions` and
  `=MotorImagery` on that site.
- **Licence.** None stated. Neither listing names a licence for the
  collection or for a member, and none of the three member pages does. The
  UEA listing links a "Citation Policy" at
  <https://www.timeseriesclassification.com/citationpolicy.php>, which
  answered "You have tried to access a non-existent file". Read on
  2026-12-24. Whether redistribution is allowed cannot be determined.
- **Access.** The UCR archive is "about 260 MB in zipped format" and the
  page says the briefing document "also contains the password". The UEA
  files are direct links.

| Criterion | Result | Basis |
|---|---|---|
| C1 | pass | The three member pages read describe accelerometer and ECoG recordings. |
| C2 | **fail** | No licence is stated, and the UCR download needs a password from a PDF. |
| C3 | pass | The members read have one label per series. |
| C4 | varies | Epilepsy: 3 dimensions, 4 classes, length 207. BasicMotions: 6 dimensions, 4 classes, length 100. MotorImagery: 64 dimensions, 2 classes, length 3000. |
| C5 | varies | The three members read have 275, 80 and 378 series. All are short of 3,400. |
| C6 | **fail** | The pages read name participants (six in Epilepsy, four students in BasicMotions) but describe no identifier for each series. |

The failure is at the collection level, so no member was scored on its own.

## Read and not listed

- **Smartphone-Based Recognition of Human Activities and Postural
  Transitions**, UCI 341
  (<https://archive.ics.uci.edu/dataset/341/smartphone-based+recognition+of+human+activities+and+postural+transitions>).
  Its page calls it "an updated version of the UCI Human Activity Recognition
  Using smartphones Dataset": the same 30 subjects and six activities, plus
  six postural-transition labels. Rule C4 drops classes the source marks as
  transitional, after which it is candidate 1 again. It is not an
  independent candidate.
- **PAMAP2 Physical Activity Monitoring**, UCI 231
  (<https://archive.ics.uci.edu/dataset/231/pamap2+physical+activity+monitoring>).
  "One line in the data files correspond to one timestamped and labeled
  instance of sensory data": a label per timestamp on continuous recordings,
  from three inertial units and a heart-rate monitor. Under C3 the sequences
  would be cut by us, so it is not a candidate.

## The choice

**Human Activity Recognition Using Smartphones is the second task.**

- Spoken Arabic Digit is rejected because its 13 channels cannot be reduced
  to four by the fixed rule (C4), and because the speaker of each series is
  not recorded (C6).
- Character Trajectories is rejected because it has 2,858 samples, fewer
  than the splits need (C5), and because all of them come from one writer
  (C6).
- The UCR and UEA archives are rejected because no licence is stated (C2)
  and no member records a group for each series (C6).

The counts under C5 are estimates from the published figures. The importer
measures the real splits against the same minima, and against the limits of
C4, and refuses to write splits that break any of them. If it refuses, that
is recorded under the amendment rule in `CRITERIA.md`, and this file is not
edited.

## Note added 2026-12-24

After the choice was committed, the chosen archive was downloaded and its
own `README.txt` was found to carry terms stricter than the repository page:
no commercial use, and a paper to cite. The licence record above is what the
page says and is left as written. See the amendment note at the end of
[`CRITERIA.md`](CRITERIA.md), under which the choice stands for
non-commercial use with both citations.
