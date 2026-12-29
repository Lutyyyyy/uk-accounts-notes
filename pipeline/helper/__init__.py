"""An optional helper model that looks at the doubtful spots of "check" notes on the scan.

    python -m pipeline helper-cases --ids x.csv     one short question and picture per doubt -> data/helper/
    python3 ask.py cases.jsonl out                  asks them (any machine; needs only the claude command)
    python -m pipeline helper-apply --ids x.csv     accepted answers -> data/results_helped/

data/results/ is only read. `helper.use: true` makes the export take data/results_helped/ where it exists.
What is accepted: see apply.py.
"""
