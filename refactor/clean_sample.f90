program clean_fortran_sample
    implicit none
    integer :: i, total

    total = 0
    do i = 1, 10
        total = total + i
    end do
    write(*, '(A,I0)') 'clean_fortran_sample: total=', total
end program clean_fortran_sample
