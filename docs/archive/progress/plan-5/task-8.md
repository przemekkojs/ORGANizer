# Task 8: done
instrument_builder.py (InstrumentPlan), organ_components/instrument_import.py, OrganService.create_profile_from_plan (rolls back: delete new profile, reload previous). Ruling: a shared enclosure goes to the first keyboard in PLAN order (Pedal first). Tests: tests/test_instrument_builder.py 12 pass.
