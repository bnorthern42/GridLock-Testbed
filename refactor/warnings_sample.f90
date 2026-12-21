! GridLock Diagnostics Fixture: Warning-Bearing Fortran Sample (refactor_warnings_f90)
! Exercises: intentional unused-variable diagnostics for fortls / gfortran -Wall QA.
! Flags: none. Expected exit: 0 (total=55).
program warnings_fortran_sample
    implicit none
    integer :: i, total, unused_var ! INTENTIONAL: -Wunused-variable
    real :: unused_real             ! INTENTIONAL: -Wunused-variable

    total = 0
    do i = 1, 10
        total = total + i
    end do
    write(*, '(A,I0)') 'warnings_fortran_sample: total=', total
end program warnings_fortran_sample
