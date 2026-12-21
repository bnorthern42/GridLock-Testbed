program warnings_fortran_sample
    implicit none
    integer :: i, total, unused_var
    real :: unused_real

    total = 0
    do i = 1, 10
        total = total + i
    end do
    write(*, '(A,I0)') 'warnings_fortran_sample: total=', total
end program warnings_fortran_sample
