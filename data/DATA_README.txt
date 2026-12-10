CAPSTONE 02_Retail — v2.0
Synthetic data only; no external dataset or credentials needed.

1. Read the project PDF (editable DOCX is also included).
2. Start with dev/ (10,000 primary records). standard/ contains 1,000,000 primary records.
3. dev and standard are separate datasets, NOT subsets; never merge them.
4. Run integrity checks from the package directory:
   python verify_integrity.py dev
   python verify_integrity.py standard
5. Read MANIFEST.json for actual counts and SHA-256. The PDF contains the field contract and quality rules.
6. *.gz are compressed CSV or JSON Lines; decompress or stream with gzip.
7. quality_fixture.jsonl is a separate isolated test, not part of main data. Use an empty target with matching reference tables.
8. To regenerate offline using Python 3.10+ (no external packages):
   python generate.py retail --rows 1000000 --seed 42 --out generated_standard
   python generate.py retail --rows 10000000 --seed 42 --out generated_large
   python generate.py retail --rows 100000000 --seed 42 --out generated_extreme
   Output directory must be empty. Large/extreme are OPTIONAL, not prebuilt, not benchmarked; ensure disk/time capacity first. Counts of auxiliary rows vary by scale. 
9. For benchmarking, keep seed, dataset size and infrastructure fixed between runs. Generate Parquet from supplied data as part of the exercise if comparing formats.
10. Both delivered scales were generated and independently validated. Full Docker/Kubernetes application deployment is not validated. No student solution is provided.
