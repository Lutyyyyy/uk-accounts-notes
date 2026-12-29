"""From a finished export to a package that can be shared: facts, Stata files, hand check, info sheet, README, zip.

    python -m release <step> --config runs/<run>.yaml        steps, in order: facts, draw, (check the drawn notes by hand), score, stata, sheet, pack

Everything specific to one dataset stands in the `release:` block of the run's settings file.
"""
