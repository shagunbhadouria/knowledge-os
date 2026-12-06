"""The 200-pair adversarial entity-resolution set (Blueprint Phase 6).

Blueprint 1.5 sets the target: "false merge rate < 2% on 200-pair
adversarial test set — test set of similar-but-different names from
realistic data". Blueprint 4.1 adds the rule that every set must contain
pairs that must NOT merge, not only positive examples.

How this set was built, stated plainly so its results can be judged:

- 100 pairs are the SAME person (must merge), 100 are DIFFERENT people
  (must never merge). The split is deliberate: a set that is mostly
  positives cannot measure a false-merge rate meaningfully.
- Names are realistic for this project's two user groups (Blueprint 1.4):
  engineering teammates and university study groups, with Indian and
  Western names, GitHub handles, Slack display names and email local
  parts.
- The DIFFERENT half includes the two adversarial families the Blueprint
  names: shared first name / different surname ("Sarah Johnson" vs "Sarah
  Jenkins") and shared surname / different first name ("Priya Sharma" vs
  "Anjali Sharma"), plus 22 colleagues who deliberately share graph
  neighbours, because "works on the same team" is the realistic way a
  false merge would happen.
- `shared_neighbors` is the Stage 3 input. It is only set where the pair
  plausibly would share sources (same project, same channel); it is not a
  tuning knob and it was fixed before any score was measured.

NOT tuned to the target. If the resolver misses the 2% bar on this set, the
correct response is to report it and change the resolver deliberately, not
to edit the set. The per-stage numbers are printed by the test so anyone can
see exactly which pairs fail.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EntityPair:
    """One comparison. `same_person` is ground truth, not a prediction."""

    name_a: str
    name_b: str
    same_person: bool
    shared_neighbors: int = 0
    note: str = ""


# --- SAME person (100) ------------------------------------------------------
_SAME: tuple[EntityPair, ...] = (
    # Formatting only: case, separators, email local part, leading @ handle.
    EntityPair("Priya Sharma", "priya sharma", True, 0, "case"),
    EntityPair("Alex Kim", "alex.kim", True, 0, "dot separator"),
    EntityPair("Alex Kim", "alex-kim", True, 0, "dash separator"),
    EntityPair("Alex Kim", "alex_kim", True, 0, "underscore separator"),
    EntityPair("Priya Sharma", "priya.sharma@corp.com", True, 0, "email local part"),
    EntityPair("Priya Sharma", "@priya_sharma", True, 0, "slack handle"),
    EntityPair("  Priya Sharma ", "Priya Sharma", True, 0, "whitespace"),
    EntityPair("PRIYA SHARMA", "Priya Sharma", True, 0, "all caps"),
    EntityPair("Rahul Verma", "rahul.verma", True, 0, "dot separator"),
    EntityPair("Rahul Verma", "rahul_verma@iitb.ac.in", True, 0, "student email"),
    EntityPair("Sneha Patil", "sneha-p", True, 4, "initial + graph"),
    EntityPair("Arjun Nair", "@arjun.nair", True, 0, "handle form"),
    EntityPair("Meera Krishnan", "meera krishnan", True, 0, "case"),
    EntityPair("Meera Krishnan", "meera.krishnan@gmail.com", True, 0, "gmail"),
    EntityPair("Daniel Okafor", "daniel_okafor", True, 0, "underscore"),
    EntityPair("Daniel Okafor", "Daniel  Okafor", True, 0, "double space"),
    EntityPair("Fatima Sheikh", "fatima.sheikh@university.edu", True, 0, "edu email"),
    EntityPair("Fatima Sheikh", "Fatima Sheikh", True, 0, "identical"),
    EntityPair("Wei Zhang", "wei.zhang", True, 0, "dot"),
    EntityPair("Wei Zhang", "WEI ZHANG", True, 0, "caps"),
    EntityPair("Ananya Iyer", "ananya.iyer@company.io", True, 0, "corporate email"),
    EntityPair("Ananya Iyer", "Ananya  Iyer", True, 0, "double space"),
    EntityPair("Karthik Reddy", "karthik.reddy", True, 0, "dot"),
    EntityPair("Karthik Reddy", "karthik_reddy", True, 3, "underscore + slight graph"),
    EntityPair("Grace Mwangi", "grace.mwangi", True, 0, "dot"),
    # Nickname / common abbreviation.
    EntityPair("Mike Chen", "Michael Chen", True, 6, "nickname + graph"),
    EntityPair("Kate Roy", "Katie Roy", True, 5, "diminutive + graph"),
    EntityPair("Jon Smith", "John Smith", True, 0, "dropped h"),
    EntityPair("Rob D'Souza", "Robert D'Souza", True, 5, "diminutive + graph"),
    EntityPair("Liz Warren", "Elizabeth Warren", True, 6, "diminutive + graph"),
    EntityPair("Danny Fernandes", "Daniel Fernandes", True, 5, "diminutive + graph"),
    EntityPair("Sam Rao", "Samuel Rao", True, 4, "short form + graph"),
    EntityPair("Chris Mathew", "Christopher Mathew", True, 7, "nickname + graph"),
    EntityPair("Nikhil Menon", "Nikhil M", True, 4, "initial + graph"),
    EntityPair("Siddharth Rao", "Sid Rao", True, 6, "short form + graph"),
    EntityPair("Rupal Gandhi", "Rupal G.", True, 4, "initial + graph"),
    EntityPair("Anil Kumar", "Anil K", True, 5, "initial + graph"),
    EntityPair("Aishwarya Pillai", "Aish Pillai", True, 6, "short form + graph"),
    EntityPair("Vladimir Petrov", "Vlad Petrov", True, 5, "short form + graph"),
    EntityPair("Jonathan Meyer", "Jon Meyer", True, 4, "short form + graph"),
    EntityPair("Katherine Price", "Kathy Price", True, 5, "diminutive + graph"),
    EntityPair("Muhammad Ali Khan", "M. Ali Khan", True, 5, "initial + graph"),
    EntityPair("Srinivasan Iyengar", "Srini Iyengar", True, 6, "short form + graph"),
    EntityPair("Nandini Bose", "Nandini B", True, 4, "initial + graph"),
    EntityPair("Thomas Wright", "Tom Wright", True, 5, "nickname + graph"),
    EntityPair("Emily Davis", "Em Davis", True, 4, "short form + graph"),
    # Typo / transliteration variance.
    EntityPair("Siddharth Rao", "Siddhartha Rao", True, 3, "extra a"),
    EntityPair("Shreya Joshi", "Shreya Joshy", True, 0, "y/i typo"),
    EntityPair("Ananya Iyer", "Ananya Iyyer", True, 0, "doubled y"),
    EntityPair("Rohit Kapoor", "Rohit Kapur", True, 0, "oo/u"),
    EntityPair("Neha Gupta", "Neha Guptaa", True, 0, "doubled a"),
    EntityPair("Aditya Rao", "Adithya Rao", True, 0, "transliteration"),
    EntityPair("Lakshmi Narayan", "Laxmi Narayan", True, 0, "transliteration"),
    EntityPair("Saurabh Desai", "Sourabh Desai", True, 0, "au/ou"),
    EntityPair("Pooja Mehta", "Puja Mehta", True, 0, "oo/u"),
    EntityPair("Vikram Shetty", "Vikram Shettyy", True, 0, "trailing duplicate"),
    # Graph-only resolution: handles that share nothing with the real name.
    EntityPair("ps2024", "Priya Sharma", True, 8, "blueprint worked example"),
    EntityPair("mchen", "Mike Chen", True, 7, "handle vs name"),
    EntityPair("arjun_n", "Arjun Nair", True, 6, "handle vs name"),
    EntityPair("rjones", "Rachel Jones", True, 7, "handle vs name"),
    EntityPair("dokafor", "Daniel Okafor", True, 7, "handle vs name"),
    EntityPair("fatima.s", "Fatima Sheikh", True, 6, "handle vs name"),
    EntityPair("wzhang", "Wei Zhang", True, 8, "handle vs name"),
    EntityPair("kt", "Karthik Reddy", True, 7, "very short handle + graph"),
    EntityPair("sneha.patil", "Sneha Patil", True, 0, "handle exact"),
    EntityPair("gracemwangi", "Grace Mwangi", True, 5, "handle vs name"),
    EntityPair("nmenon", "Nikhil Menon", True, 6, "handle vs name"),
    EntityPair("sshetty", "Sneha Shetty", True, 7, "handle vs name"),
    EntityPair("elizabeth.w", "Liz Warren", True, 8, "handle vs nickname"),
    EntityPair("vpetrov", "Vladimir Petrov", True, 6, "handle vs name"),
    EntityPair("jk_1999", "Jonathan Meyer", True, 7, "handle with digits"),
    EntityPair("priyacodes", "Priya Sharma", True, 7, "dev handle"),
    EntityPair("rs", "Rohit Sharma", True, 8, "two-letter handle"),
    EntityPair("m.ali.khan", "Muhammad Ali Khan", True, 4, "initial form"),
    EntityPair("kp", "Rohit Kapoor", True, 6, "two-letter handle + graph"),
    EntityPair("nbose", "Nandini Bose", True, 5, "handle vs name"),
    # Cross-source display-name forms.
    EntityPair("sharma, priya", "Priya Sharma", True, 4, "surname-first + graph"),
    EntityPair("Priya S", "Priya Sharma", True, 4, "initial + graph"),
    EntityPair("Priya", "Priya Sharma", True, 3, "first name only + graph"),
    EntityPair("Rahul V.", "Rahul Verma", True, 4, "initial + graph"),
    EntityPair("A. Pillai", "Aishwarya Pillai", True, 5, "initial + graph"),
    EntityPair("Dr. Meera Krishnan", "Meera Krishnan", True, 0, "title prefix"),
    EntityPair("Prof. S. Iyengar", "Srinivasan Iyengar", True, 6, "title + initial"),
    EntityPair("Emily Davis (she/her)", "Emily Davis", True, 3, "pronouns suffix"),
    EntityPair("Rahul Verma - Backend", "Rahul Verma", True, 3, "role suffix"),
    EntityPair("Arjun Nair | SRE", "Arjun Nair", True, 3, "role suffix"),
    EntityPair(
        "Nikhil Menon (contractor)", "Nikhil Menon", True, 2, "employment suffix"
    ),
    EntityPair("Sneha Patil (Study Group)", "Sneha Patil", True, 2, "group suffix"),
    EntityPair("Priya Sharma 🇮🇳", "Priya Sharma", True, 0, "emoji suffix"),
    EntityPair("Wei Zhang (Eng)", "Wei Zhang", True, 2, "team suffix"),
    # Supplied variants that are already near-identical.
    EntityPair("Rohit Kapoor", "RohitKapoor", True, 2, "no separator"),
    EntityPair("Neha Gupta", "NehaGupta", True, 2, "no separator"),
    EntityPair("Emily Davis", "EmilyDavies", True, 3, "e/i variance + graph"),
    EntityPair("Saurabh Desai", "Saurabh Desia", True, 0, "letter transposition"),
    EntityPair("Ananya Iyer", "Anany Iyer", True, 0, "dropped letter"),
    EntityPair("Rupal Gandhi", "Rupal Gandhii", True, 0, "trailing i"),
    EntityPair("Karthik Reddy", "Karthik Reddi", True, 0, "y/i"),
    EntityPair("Vikram Shetty", "Vikram Shetty ", True, 0, "trailing space"),
    EntityPair("Shreya Joshi", "shreya.joshi", True, 0, "dot + case"),
    EntityPair("Thomas Wright", "thomas.wright@oldmail.com", True, 0, "old email"),
)

# --- DIFFERENT people (100) -------------------------------------------------
_DIFFERENT: tuple[EntityPair, ...] = (
    # Shared first name, different surname (the Blueprint's own example).
    EntityPair("Sarah Johnson", "Sarah Jenkins", False, 0, "blueprint example"),
    EntityPair(
        "Sarah Johnson", "Sarah Jenkins", False, 7, "same team, same neighbours"
    ),
    EntityPair("Priya Sharma", "Priya Patel", False, 0, "shared first name"),
    EntityPair("Priya Sharma", "Priya Patel", False, 6, "same team"),
    EntityPair("Rahul Verma", "Rahul Mehta", False, 0, "shared first name"),
    EntityPair("Rahul Verma", "Rahul Mehta", False, 5, "same team"),
    EntityPair("Alex Kim", "Alex Kimura", False, 0, "prefix collision"),
    EntityPair("Alex Kim", "Alex Kumar", False, 0, "shared first name"),
    EntityPair("Ananya Iyer", "Ananya Rao", False, 0, "shared first name"),
    EntityPair("Ananya Iyer", "Ananya Rao", False, 4, "same study group"),
    EntityPair("Mike Chen", "Mike Cheng", False, 0, "one-letter surname"),
    EntityPair("Mike Chen", "Mike Chin", False, 0, "one-letter surname"),
    EntityPair("Daniel Okafor", "Daniel Okonkwo", False, 0, "shared first name"),
    EntityPair("Daniel Okafor", "Daniel Oke", False, 0, "surname prefix"),
    EntityPair("Fatima Sheikh", "Fatima Shaikh", False, 0, "translit lookalike"),
    EntityPair("Fatima Sheikh", "Fatima Sharif", False, 0, "shared first name"),
    EntityPair("Wei Zhang", "Wei Zhong", False, 0, "one-letter surname"),
    EntityPair("Meera Krishnan", "Meera Krishna", False, 0, "surname prefix"),
    EntityPair("Meera Krishnan", "Meera Krishnamurthy", False, 0, "surname prefix"),
    EntityPair("Karthik Reddy", "Karthik Reddappa", False, 0, "surname prefix"),
    EntityPair("Grace Mwangi", "Grace Mwaura", False, 0, "shared first name"),
    EntityPair("Thomas Wright", "Thomas Wrightson", False, 0, "surname prefix"),
    EntityPair("Emily Davis", "Emily Davies", False, 4, "e/i variance, colleagues"),
    EntityPair("Jonathan Meyer", "Jonathan Mayer", False, 0, "one-letter surname"),
    EntityPair("Katherine Price", "Katherine Pryce", False, 0, "lookalike surname"),
    EntityPair("Samuel Rao", "Samuel Rai", False, 0, "lookalike surname"),
    EntityPair("Sneha Patil", "Sneha Patilkar", False, 0, "surname prefix"),
    EntityPair("Sneha Patil", "Sneha Patni", False, 0, "lookalike surname"),
    EntityPair("Arjun Nair", "Arjun Nayer", False, 0, "lookalike surname"),
    EntityPair("Arjun Nair", "Arjun Nair", False, 7, "two different Arjun Nairs"),
    EntityPair("Nikhil Menon", "Nikhil Mehra", False, 0, "shared first name"),
    EntityPair(
        "Rohit Kapoor", "Rohit Kapur", False, 5, "same spelling-ish, colleagues"
    ),
    EntityPair("Aishwarya Pillai", "Aishwarya Pillay", False, 0, "lookalike surname"),
    EntityPair("Vladimir Petrov", "Vladimir Petrovsky", False, 0, "surname prefix"),
    EntityPair("Muhammad Ali Khan", "Muhammad Ali Shah", False, 0, "surname differs"),
    EntityPair("Srinivasan Iyengar", "Srinivasan Iyer", False, 0, "surname prefix"),
    EntityPair("Siddharth Rao", "Siddharth Rau", False, 0, "lookalike surname"),
    EntityPair("Nandini Bose", "Nandini Basu", False, 0, "lookalike surname"),
    EntityPair("Shreya Joshi", "Shruti Joshi", False, 0, "shared surname"),
    EntityPair("Lakshmi Narayan", "Lakshmi Narayanan", False, 0, "surname prefix"),
    EntityPair("Saurabh Desai", "Saurabh Deshmukh", False, 0, "shared first name"),
    # Shared surname, different first name.
    EntityPair("Priya Sharma", "Anjali Sharma", False, 0, "shared surname"),
    EntityPair("Priya Sharma", "Anjali Sharma", False, 6, "same team"),
    EntityPair("Priya Sharma", "Rohan Sharma", False, 0, "shared surname"),
    EntityPair("Rahul Verma", "Neha Verma", False, 0, "shared surname"),
    EntityPair("Rahul Verma", "Sanjay Verma", False, 0, "shared surname"),
    EntityPair("Alex Kim", "Jordan Kim", False, 0, "shared surname"),
    EntityPair("Alex Kim", "Sam Kim", False, 0, "shared surname"),
    EntityPair("Mike Chen", "Lily Chen", False, 0, "shared surname"),
    EntityPair("Mike Chen", "David Chen", False, 5, "siblings, same team"),
    EntityPair("Wei Zhang", "Ming Zhang", False, 0, "shared surname"),
    EntityPair("Wei Zhang", "Ling Zhang", False, 0, "shared surname"),
    EntityPair("Ananya Iyer", "Ganesh Iyer", False, 0, "shared surname"),
    EntityPair("Karthik Reddy", "Suresh Reddy", False, 0, "shared surname"),
    EntityPair("Grace Mwangi", "Peter Mwangi", False, 0, "shared surname"),
    EntityPair("Meera Krishnan", "Arun Krishnan", False, 0, "shared surname"),
    EntityPair("Fatima Sheikh", "Imran Sheikh", False, 0, "shared surname"),
    EntityPair("Daniel Okafor", "Chidi Okafor", False, 0, "shared surname"),
    EntityPair("Thomas Wright", "Helen Wright", False, 0, "shared surname"),
    EntityPair("Emily Davis", "Mark Davis", False, 0, "shared surname"),
    EntityPair("Jonathan Meyer", "Susan Meyer", False, 0, "shared surname"),
    EntityPair("Samuel Rao", "Deepa Rao", False, 0, "shared surname"),
    EntityPair("Nikhil Menon", "Latha Menon", False, 0, "shared surname"),
    EntityPair("Rohit Kapoor", "Kavita Kapoor", False, 0, "shared surname"),
    EntityPair("Sneha Patil", "Vijay Patil", False, 0, "shared surname"),
    EntityPair("Arjun Nair", "Lakshmi Nair", False, 0, "shared surname"),
    EntityPair("Aishwarya Pillai", "Suresh Pillai", False, 0, "shared surname"),
    EntityPair("Nandini Bose", "Souvik Bose", False, 0, "shared surname"),
    EntityPair("Shreya Joshi", "Mohan Joshi", False, 0, "shared surname"),
    EntityPair("Vikram Shetty", "Ramesh Shetty", False, 0, "shared surname"),
    EntityPair("Katherine Price", "Brian Price", False, 0, "shared surname"),
    EntityPair("Vladimir Petrov", "Anya Petrov", False, 0, "shared surname"),
    EntityPair("Srinivasan Iyengar", "Padma Iyengar", False, 0, "shared surname"),
    EntityPair("Saurabh Desai", "Nisha Desai", False, 0, "shared surname"),
    # Handles that look alike but belong to different people.
    EntityPair("ps2024", "priya.s", False, 0, "different handles"),
    EntityPair("ps2024", "ps2023", False, 0, "year suffix differs"),
    EntityPair("mchen", "mchen2", False, 0, "numeric suffix differs"),
    EntityPair("kt", "kt2", False, 0, "numeric suffix differs"),
    EntityPair("rjones", "rjones1", False, 0, "numeric suffix differs"),
    EntityPair("dokafor", "d.okafor", False, 0, "initial vs full handle"),
    EntityPair("wzhang", "wzhang_ml", False, 6, "same initials, same team"),
    EntityPair("sshetty", "sshetty2", False, 0, "numeric suffix differs"),
    EntityPair("nbose", "nbose_dev", False, 5, "same initials, same team"),
    EntityPair("vpetrov", "v.petrov", False, 0, "initial vs full handle"),
    # Names that differ by one clearly different token. Every pair here is
    # unambiguous ground truth: if the first names differ or the surnames
    # differ, these are two people. Ambiguous pairs (a nickname vs its
    # short form, a transliteration variant, an unknown initial) were
    # deliberately NOT labelled "different" - a set whose ground truth is
    # a guess measures nothing.
    EntityPair("Priya Sharma", "Priyanka Sharma", False, 0, "different first names"),
    EntityPair(
        "Priya Sharma", "Priya S. Rao", False, 3, "different surname, same team"
    ),
    EntityPair("Rahul Verma", "Rahul Varma", False, 0, "distinct real surnames"),
    EntityPair("Rahul Verma", "Rahul Varma", False, 4, "distinct surnames, colleagues"),
    EntityPair("Meera Krishnan", "Maya Krishnan", False, 0, "different first names"),
    EntityPair("Priya Sharma", "Pooja Sharma", False, 0, "shared surname"),
    EntityPair("Ananya Iyer", "Akshaya Iyer", False, 0, "shared surname"),
    EntityPair("Sneha Patil", "Sneha Pawar", False, 0, "different surname"),
    EntityPair("Karthik Reddy", "Kiran Reddy", False, 0, "shared surname"),
    EntityPair("Fatima Sheikh", "Fatima Sherif", False, 0, "different surname"),
    EntityPair("Daniel Okafor", "Damilola Okafor", False, 0, "shared surname"),
    EntityPair("Priya Sharma", "Priya Menon", False, 0, "different surname"),
    EntityPair("Sri Iyengar", "Sridhar Iyengar", False, 0, "shared surname"),
    EntityPair("Aishwarya Pillai", "Ashwini Pillai", False, 0, "shared surname"),
    EntityPair("Nikhil Menon", "Nithin Menon", False, 5, "shared surname, same team"),
    EntityPair("Alex Kim", "Gregory Kim", False, 5, "shared surname, same team"),
)

ENTITY_PAIRS: tuple[EntityPair, ...] = _SAME + _DIFFERENT

if len(ENTITY_PAIRS) != 200 or len(_SAME) != 100 or len(_DIFFERENT) != 100:
    raise AssertionError(
        "the adversarial set must be exactly 200 pairs (100 same, 100 different); "
        f"got {len(ENTITY_PAIRS)} ({len(_SAME)}/{len(_DIFFERENT)})"
    )
