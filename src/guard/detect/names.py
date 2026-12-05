"""First-name lists used to tag person placeholders with gender (<PERSON_F_1>, <PERSON_M_1>).

Hindi verbs agree with the subject's gender ("likhi" vs "likha"). A gendered placeholder lets
the LLM write the reply correctly. Names not in either list get a plain <PERSON_N>.
Lists are common Indian first names in Latin and Devanagari script; extend as needed.
Names used for both genders (Kiran, Sunny) are left out on purpose.
"""

from __future__ import annotations

FEMALE = frozenset(
    """
    aarti aishwarya akanksha ananya anita anjali ankita anushka aparna archana asha
    bhavna deepa deepika divya diya fatima gauri geeta isha jaya jyoti kajal kavita kavya
    khushi komal lakshmi lata madhuri mamta manisha meena meera megha monika
    nandini neha nidhi nikita nisha pallavi pooja poonam prachi pratibha preeti priya
    priyanka radha rani rashmi rekha renu riya ritu sakshi sangeeta sapna sarita savita
    seema shalini shilpa shreya shruti simran sneha sonal sonia suman sunita swati tanvi
    tanya usha vandana varsha vidya zoya ayesha sana nazia
    प्रिया अंजलि स्नेहा पूजा नेहा सीमा सुनीता गीता रेखा कविता ज्योति आरती दिव्या
    """.split()
)

MALE = frozenset(
    """
    aakash abhishek aditya ajay akash akshay alok amit amitabh anand anil ankit anuj
    arjun arun ashish ashok bharat deepak dev dhruv dinesh gaurav gopal harish hemant
    imran irfan jatin karan kartik kunal lokesh mahesh manish manoj mohan mukesh naresh
    naveen nikhil nitin pankaj pradeep prakash pranav prashant rahul raj rajesh rakesh
    ramesh ravi rohan rohit sachin sahil sameer sandeep sanjay santosh saurabh shivam
    shubham siddharth sunil suresh tarun tushar varun vijay vikas vikram vinay vinod
    vishal vivek yash yogesh aamir salman faisal arif
    राहुल विक्रम अर्जुन अमित रोहित सुरेश रमेश राजेश संजय विजय अनिल मनोज दीपक
    """.split()
)


# Titles before a name. Gendered ones decide when the first name is not in the lists.
TITLES_F = frozenset(
    "smt smt. shrimati srimati mrs mrs. ms ms. miss kumari km km. sushri bibi begum "
    "श्रीमती सुश्री कुमारी".split()
)
TITLES_M = frozenset("mr mr. shri sri shree janab श्री".split())
TITLES = (
    TITLES_F
    | TITLES_M
    | frozenset("dr dr. prof prof. er er. adv adv. capt capt. col col. डॉ डॉ. प्रो".split())
)


def gender_of(full_name: str) -> str | None:
    """'F', 'M', or None when the first name is unknown or ambiguous."""
    parts = [p.strip(",").casefold() for p in full_name.split()]
    hint = None
    while parts and (parts[0] in TITLES or parts[0].rstrip(".") in TITLES):
        title = parts.pop(0)
        if title in TITLES_F or title.rstrip(".") in TITLES_F:
            hint = "F"
        elif title in TITLES_M or title.rstrip(".") in TITLES_M:
            hint = "M"
    if not parts:
        return hint
    first = parts[0].strip(".")
    in_f, in_m = first in FEMALE, first in MALE
    if in_f == in_m:
        return hint  # unknown, or listed as both: the title decides, if any
    return "F" if in_f else "M"


# Hinglish words the model sometimes tags as a person when they start a sentence.
# A PERSON span made only of these words is dropped.
NOT_NAMES = frozenset(
    """
    isko usko inko unko isse usse mujhe mujhko humko hume hamein aap aapko aapka tum tumko
    tera teri mera meri mere main hum woh yeh ye wo kal aaj abhi haan nahi accha acha theek
    please plz pls bhai bhaiya didi yaar sir madam ji janamdin janmdin namaste dhanyavad
    """.split()
)


# Form and table labels the model sometimes tags as a person ("Phone" in a "Field | Value"
# table, seen in a 169-page stress test). One such false name would be swept everywhere.
FIELD_LABELS = frozenset(
    """
    name phone mobile email e-mail address pan aadhaar dob gender card account ifsc upi
    signature date field value type number no id contact
    """.split()
)


def is_not_name(span: str) -> bool:
    words = [w.strip(".,!?:").casefold() for w in span.split()]
    return bool(words) and all(w in NOT_NAMES or w in FIELD_LABELS for w in words)
