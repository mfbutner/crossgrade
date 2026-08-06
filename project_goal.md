## Goal
I want to create a grading harness that can work on both the Prairie Learn and Grade Scope platforms. 

- This harness should be built on top of python's unittest framework. 
- I like the decorator style syntax used in the [gradescope-utils](https://github.com/gradescope/gradescope-utils) whose use is demoed in https://github.com/gradescope/autograder_samples/blob/master/python/src/tests/test_simple.py as a starting point for the **style** of writing tests though not necessarily the implementation. Some other likely differences are  
  1. we may not have all of the decorators they have
  2. May have more decorators then they 
  3. Will want the ability to set some attributes with the tests themselves as some might depend on the results of the test
- Ideally the tests written using the harness would be agnostic of the platform they are running on with little to no configuration within the tests themselves


## Platform AutoGrader Requirements and Specifications

- Prairie Learn: https://docs.prairielearn.com/externalGrading/
- Grade Scope
  - Basic Specification: https://gradescope-autograders.readthedocs.io/en/latest/specs/
  - Manual Docker Configuration (which I do want to use): https://gradescope-autograders.readthedocs.io/en/latest/manual_docker/

  



