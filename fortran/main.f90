! GridLock Fixture: Fortran Base Target (fortran_demo)
! Exercises: 2D/3D column-major allocatable array inspection, module procedure
! stepping, and deterministic printed checksums (checksum2d=474.0, checksum3d=744.0).
! Flags: none. Expected exit: 0.
program fortran_demo
    use, intrinsic :: iso_fortran_env, only: real64
    use stencil_mod, only: init_fields, step_stencil_2d, compute_checksum
    implicit none

    real(real64), allocatable :: field_a(:, :), field_b(:, :)
    real(real64), allocatable :: volume(:, :, :)
    real(real64) :: checksum2d, checksum3d
    integer :: step

    call init_fields(field_a, volume)
    allocate(field_b(size(field_a, 1), size(field_a, 2)))

    do step = 1, 5
        call step_stencil_2d(field_a, field_b)
        field_a = field_b
        ! CHECKPOINT: fortran_stencil_step (step=1..5)
    end do

    checksum2d = compute_checksum(field_a)
    checksum3d = sum(volume)

    ! CHECKPOINT: fortran_summary
    write(*, '(A,F12.4,A,F12.4)') 'fortran_demo: checksum2d=', checksum2d, ' checksum3d=', checksum3d

    deallocate(field_a, field_b, volume)
end program fortran_demo
