! GridLock Fixture: Fortran Base Module (stencil_mod.f90)
! Exercises: modern free-form Fortran modules, allocatable 2D/3D column-major
! arrays, and a 5-point stencil kernel for Array Plotter & Variables inspection.
module stencil_mod
    use, intrinsic :: iso_fortran_env, only: real64
    implicit none
    private
    public :: init_fields, step_stencil_2d, compute_checksum

contains

    ! Allocates and initializes 2D (8x6) and 3D (4x4x3) arrays in column-major order
    subroutine init_fields(grid2d, grid3d)
        real(real64), allocatable, intent(out) :: grid2d(:, :)
        real(real64), allocatable, intent(out) :: grid3d(:, :, :)
        integer :: i, j, k

        allocate(grid2d(8, 6))
        allocate(grid3d(4, 4, 3))

        do j = 1, size(grid2d, 2)
            do i = 1, size(grid2d, 1)
                grid2d(i, j) = real(i + 10 * j, real64) * 0.25_real64
            end do
        end do

        do k = 1, size(grid3d, 3)
            do j = 1, size(grid3d, 2)
                do i = 1, size(grid3d, 1)
                    grid3d(i, j, k) = real(i + 2 * j + 4 * k, real64)
                end do
            end do
        end do
    end subroutine init_fields

    subroutine step_stencil_2d(src, dst)
        real(real64), intent(in) :: src(:, :)
        real(real64), intent(out) :: dst(:, :)
        integer :: i, j, nx, ny

        nx = size(src, 1)
        ny = size(src, 2)
        dst = src

        do j = 2, ny - 1
            do i = 2, nx - 1
                dst(i, j) = 0.2_real64 * (src(i, j) + src(i - 1, j) + src(i + 1, j) &
                                        + src(i, j - 1) + src(i, j + 1))
            end do
        end do
    end subroutine step_stencil_2d

    pure function compute_checksum(arr) result(total)
        real(real64), intent(in) :: arr(:, :)
        real(real64) :: total
        total = sum(arr)
    end function compute_checksum

end module stencil_mod
